//! Windows Graphics Capture primitives shared by observation and recording.
//!
//! Each session, immediate context and free-threaded frame pool lives on its
//! caller's thread. Only the ABI and readback code are shared.

use std::{
    ffi::{CStr, c_void},
    io,
    ptr::{null, null_mut},
    rc::Rc,
    thread,
    time::{Duration, Instant},
};
use windows_sys::{
    Win32::{
        Foundation::{FreeLibrary, HMODULE, HWND, POINT},
        Graphics::Gdi::*,
        System::LibraryLoader::{GetProcAddress, LOAD_LIBRARY_SEARCH_SYSTEM32, LoadLibraryExW},
    },
    core::{GUID, IInspectable_Vtbl, IUnknown_Vtbl, w},
};

use super::{CaptureGuard, Rect, RgbaImage, capture, pixels};

type Result<T> = std::result::Result<T, Error>;
pub(crate) type Raw = *mut c_void;
pub(crate) type Out = *mut Raw;
pub(crate) type Key = *const GUID;
pub(crate) type Action = unsafe extern "system" fn(Raw) -> i32;
pub(crate) type Get = unsafe extern "system" fn(Raw, Out) -> i32;

#[derive(Debug, thiserror::Error)]
pub(crate) enum Error {
    #[error("{0} failed ({1:#010x})")]
    Api(&'static str, i32),
    #[error("{0}")]
    Missing(String),
    #[error("{0}")]
    Invalid(&'static str),
    #[error("Windows capture contains protected content")]
    Protected,
    #[error("Native capture retired")]
    Retired,
}

impl Error {
    fn device_lost(&self) -> bool {
        // DXGI_ERROR_DEVICE_REMOVED, DEVICE_HUNG, DEVICE_RESET, DRIVER_INTERNAL_ERROR.
        matches!(self, Self::Api(_, hr) if matches!(*hr as u32, 0x887a_0005..=0x887a_0007 | 0x887a_0020))
    }

    fn unsupported(&self) -> bool {
        matches!(self, Self::Missing(_))
            || matches!(self, Self::Api(_, hr) if capture::unsupported(*hr))
    }
}

pub(crate) fn check(hr: i32, operation: &'static str) -> Result<()> {
    if hr < 0 {
        Err(Error::Api(operation, hr))
    } else {
        Ok(())
    }
}

pub(crate) struct Library(HMODULE);
impl Library {
    pub(crate) fn load(name: *const u16) -> Result<Self> {
        let handle = unsafe { LoadLibraryExW(name, null_mut(), LOAD_LIBRARY_SEARCH_SYSTEM32) };
        if handle.is_null() {
            let e = io::Error::last_os_error();
            return Err(match e.raw_os_error() {
                Some(126 | 1157) => Error::Missing(e.to_string()),
                Some(n) => Error::Api("LoadLibraryExW", (0x8007_0000 | n as u32) as i32),
                None => Error::Invalid("LoadLibraryExW failed"),
            });
        }
        Ok(Self(handle))
    }

    // The caller supplies the exact ABI of a named system export and retains
    // the library until all calls and COM objects from that export are done.
    pub(crate) unsafe fn symbol<T: Copy>(&self, name: &CStr) -> Result<T> {
        let address = unsafe { GetProcAddress(self.0, name.as_ptr().cast()) }.ok_or_else(|| {
            match io::Error::last_os_error().raw_os_error() {
                Some(127) => {
                    Error::Missing(format!("Missing Windows export {}", name.to_string_lossy()))
                }
                Some(n) => Error::Api("GetProcAddress", (0x8007_0000 | n as u32) as i32),
                None => Error::Invalid("GetProcAddress failed"),
            }
        })?;
        Ok(unsafe { std::mem::transmute_copy(&address) })
    }
}

impl Drop for Library {
    fn drop(&mut self) {
        unsafe {
            FreeLibrary(self.0);
        }
    }
}

// Each non-null interface owns one reference. Only the used prefix of each
// vtable is declared below. Skipped slots are pointer-sized on both ABIs.
pub(crate) struct Com<V>(pub(crate) Raw, std::marker::PhantomData<V>);

impl<V> Com<V> {
    // SAFETY: p must be a non-null owned reference to the interface V.
    pub(crate) unsafe fn from_raw(p: Raw) -> Self {
        Self(p, std::marker::PhantomData)
    }

    pub(crate) fn new(name: &'static str, get: impl FnOnce(Out) -> i32) -> Result<Self> {
        let mut p = null_mut();
        check(get(&mut p), name)?;
        if p.is_null() {
            return Err(Error::Invalid("Windows returned no interface"));
        }
        Ok(Self(p, std::marker::PhantomData))
    }

    pub(crate) fn v(&self) -> &V {
        unsafe { &**self.0.cast::<*const V>() }
    }

    pub(crate) fn query<T>(&self, iid: GUID) -> Result<Com<T>> {
        let base = unsafe { &**self.0.cast::<*const IUnknown_Vtbl>() };
        Com::new("QueryInterface", |out| unsafe {
            (base.QueryInterface)(self.0, &iid, out)
        })
    }
}

impl<V> Drop for Com<V> {
    fn drop(&mut self) {
        unsafe {
            ((**self.0.cast::<*const IUnknown_Vtbl>()).Release)(self.0);
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy, PartialEq)]
struct Size {
    width: i32,
    height: i32,
}

#[repr(C)]
struct ItemFactory {
    base: IUnknown_Vtbl,
    for_window: unsafe extern "system" fn(Raw, HWND, Key, Out) -> i32,
    for_monitor: unsafe extern "system" fn(Raw, HMONITOR, Key, Out) -> i32,
}

#[repr(C)]
struct Item {
    base: IInspectable_Vtbl,
    display_name: usize,
    size: unsafe extern "system" fn(Raw, *mut Size) -> i32,
}

fn window_item(rt: &WinRt, hwnd: HWND) -> Result<(Com<Item>, Size)> {
    let factory = rt.factory::<ItemFactory>(
        "Windows.Graphics.Capture.GraphicsCaptureItem",
        GUID::from_u128(0x3628e81b_3cac_4c60_b7f4_23ce0e0c3356),
    )?;
    static CAPTURE: std::sync::OnceLock<()> = std::sync::OnceLock::new();
    retain_capture_module(&CAPTURE, factory.v().for_window as *const u16)?;
    let iid = GUID::from_u128(0x79c3f95b_31f7_4ec2_a464_632ef5d30760);
    let item = Com::<Item>::new("CreateForWindow", |out| unsafe {
        (factory.v().for_window)(factory.0, hwnd, &iid, out)
    })?;
    let mut size = Size {
        width: 0,
        height: 0,
    };
    check(
        unsafe { (item.v().size)(item.0, &mut size) },
        "GraphicsCaptureItem.Size",
    )?;
    Ok((item, size))
}

#[repr(C)]
struct PoolFactory {
    base: IInspectable_Vtbl,
    free_threaded: unsafe extern "system" fn(Raw, Raw, i32, i32, Size, Out) -> i32,
}

#[repr(C)]
struct Pool {
    base: IInspectable_Vtbl,
    recreate: usize,
    next: Get,
    events: [usize; 2],
    session: unsafe extern "system" fn(Raw, Raw, Out) -> i32,
}

#[repr(transparent)]
#[derive(Default)]
struct TimeSpan(i64);

#[repr(C)]
struct Frame {
    base: IInspectable_Vtbl,
    surface: Get,
    time: unsafe extern "system" fn(Raw, *mut TimeSpan) -> i32,
    size: unsafe extern "system" fn(Raw, *mut Size) -> i32,
}

struct CheckedOut(Com<Frame>);

impl Drop for CheckedOut {
    fn drop(&mut self) {
        close(&self.0);
    }
}

// Release the surface reference before returning the frame to the pool.
struct Source {
    texture: Com<Texture>,
    _frame: CheckedOut,
}

#[repr(C)]
struct Cursor {
    base: IInspectable_Vtbl,
    enabled: usize,
    set_enabled: unsafe extern "system" fn(Raw, bool) -> i32,
}

#[repr(C)]
struct CaptureSession {
    base: IInspectable_Vtbl,
    start: Action,
}

#[repr(C)]
struct Closable {
    base: IInspectable_Vtbl,
    close: Action,
}

fn close<V>(object: &Com<V>) {
    if let Ok(c) = object.query::<Closable>(GUID::from_u128(0x30d5a829_7fa4_4026_83bb_d75bae4ea99e))
    {
        unsafe {
            (c.v().close)(c.0);
        }
    }
}

#[repr(C)]
struct DxgiAccess {
    base: IUnknown_Vtbl,
    interface: unsafe extern "system" fn(Raw, Key, Out) -> i32,
}

const BGRA8: u32 = 87;

#[repr(C)]
struct Texture {
    resource: [usize; 10],
    desc: unsafe extern "system" fn(Raw, *mut TextureDesc),
}

#[repr(C)]
#[derive(Default)]
struct TextureDesc {
    width: u32,
    height: u32,
    mip_levels: u32,
    array_size: u32,
    format: u32,
    sample: [u32; 2],
    usage: u32,
    bind: u32,
    cpu_access: u32,
    misc: u32,
}

#[repr(C)]
struct Device {
    base: IUnknown_Vtbl,
    buffer_and_texture_1d: [usize; 2],
    texture_2d: unsafe extern "system" fn(Raw, *const TextureDesc, Raw, Out) -> i32,
}

#[repr(C)]
#[derive(Default)]
struct Mapped {
    data: *const u8,
    pitch: u32,
    depth: u32,
}

#[repr(C)]
struct Context {
    device_child: [usize; 7],
    setters_and_draw: [usize; 7],
    map: unsafe extern "system" fn(Raw, Raw, u32, i32, u32, *mut Mapped) -> i32,
    unmap: unsafe extern "system" fn(Raw, Raw, u32),
    through_scissor_rects: [usize; 30],
    copy_region: unsafe extern "system" fn(Raw, Raw, u32, u32, u32, u32, Raw, u32, *const [u32; 6]),
    copy_resource: unsafe extern "system" fn(Raw, Raw, Raw),
    through_clear_state: [usize; 63],
    flush: unsafe extern "system" fn(Raw),
}

struct WinRt {
    base: Library,
    uninitialize: unsafe extern "system" fn(),
}

impl WinRt {
    fn new() -> Result<Self> {
        let base = Library::load(w!("combase.dll"))?;
        unsafe {
            let init: unsafe extern "system" fn(u32) -> i32 = base.symbol(c"RoInitialize")?;
            let uninitialize = base.symbol(c"RoUninitialize")?;
            check(init(1), "RoInitialize")?;
            Ok(Self { base, uninitialize })
        }
    }

    fn factory<T>(&self, class: &'static str, iid: GUID) -> Result<Com<T>> {
        type CreateString = unsafe extern "system" fn(*const u16, u32, Out) -> i32;
        type Activate = unsafe extern "system" fn(Raw, Key, Out) -> i32;
        let name: Vec<_> = class.encode_utf16().collect();
        let mut string = null_mut();
        unsafe {
            let create: CreateString = self.base.symbol(c"WindowsCreateString")?;
            let delete: Action = self.base.symbol(c"WindowsDeleteString")?;
            let activate: Activate = self.base.symbol(c"RoGetActivationFactory")?;
            check(
                create(name.as_ptr(), name.len() as u32, &mut string),
                "WindowsCreateString",
            )?;
            let factory = Com::new(class, |out| activate(string, &iid, out));
            delete(string);
            factory
        }
    }
}

impl Drop for WinRt {
    fn drop(&mut self) {
        unsafe {
            (self.uninitialize)();
        }
    }
}

struct Staging {
    texture: Com<Texture>,
    size: (u32, u32),
}

pub(crate) struct Wgc {
    session: Com<CaptureSession>,
    pool: Com<Pool>,
    staging: Option<Staging>,
    size: Size,
    gpu: Rc<Gpu>,
}

struct Gpu {
    context: Com<Context>,
    device: Com<Device>,
    _d3d: Library,
    _rt: WinRt,
}

impl Drop for Wgc {
    fn drop(&mut self) {
        close(&self.session);
        close(&self.pool);
    }
}

// WinRT and driver callbacks can outlive Close and the final COM release.
// Keep one loader reference per implementation for the process, never the
// factory, device, frame pool or apartment. Resolve by address while the
// caller owns the interface/library, without assuming a WinRT DLL name.
fn retain_capture_module(once: &std::sync::OnceLock<()>, address: *const u16) -> Result<()> {
    use windows_sys::Win32::System::LibraryLoader::{
        GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS, GetModuleHandleExW,
    };

    if once.get().is_none() {
        let mut module = null_mut();
        // SAFETY: FROM_ADDRESS treats the pointer as an address, not a string.
        if unsafe {
            GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS, address, &mut module)
        } == 0
        {
            return Err(Error::Invalid("Cannot retain Windows capture module"));
        }
        let reference = Library(module);
        if once.set(()).is_ok() {
            std::mem::forget(reference);
        }
        // Concurrent callers release their redundant reference via Drop.
    }
    Ok(())
}

impl Gpu {
    fn new(rt: WinRt) -> Result<Rc<Self>> {
        type CreateDevice = unsafe extern "system" fn(
            Raw,
            i32,
            HMODULE,
            u32,
            *const i32,
            u32,
            u32,
            Out,
            *mut i32,
            Out,
        ) -> i32;
        let d3d = Library::load(w!("d3d11.dll"))?;
        let create: CreateDevice = unsafe { d3d.symbol(c"D3D11CreateDevice")? };
        static D3D11: std::sync::OnceLock<()> = std::sync::OnceLock::new();
        retain_capture_module(&D3D11, create as *const u16)?;
        let mut immediate = null_mut();
        let device = Com::<Device>::new("D3D11CreateDevice", |out| unsafe {
            // D3D_DRIVER_TYPE_HARDWARE, BGRA_SUPPORT, D3D11_SDK_VERSION
            create(
                null_mut(),
                1,
                null_mut(),
                32,
                null(),
                0,
                7,
                out,
                null_mut(),
                &mut immediate,
            )
        })?;
        if immediate.is_null() {
            return Err(Error::Invalid("Missing D3D11 immediate context"));
        }
        let context = unsafe { Com::<Context>::from_raw(immediate) };
        Ok(Rc::new(Self {
            context,
            device,
            _d3d: d3d,
            _rt: rt,
        }))
    }

    fn flush(&self) {
        // Submit deferred releases only after the session and pool are gone.
        unsafe { (self.context.v().flush)(self.context.0) };
    }
}

fn monitor_item(rt: &WinRt, area: Rect) -> Result<Com<IInspectable_Vtbl>> {
    let factory = rt.factory::<ItemFactory>(
        "Windows.Graphics.Capture.GraphicsCaptureItem",
        GUID::from_u128(0x3628e81b_3cac_4c60_b7f4_23ce0e0c3356),
    )?;
    static CAPTURE: std::sync::OnceLock<()> = std::sync::OnceLock::new();
    retain_capture_module(&CAPTURE, factory.v().for_monitor as *const u16)?;
    let monitor = unsafe {
        MonitorFromPoint(
            POINT {
                x: area.x,
                y: area.y,
            },
            MONITOR_DEFAULTTONULL,
        )
    };
    let item_id = GUID::from_u128(0x79c3f95b_31f7_4ec2_a464_632ef5d30760);
    let item = Com::<IInspectable_Vtbl>::new("CreateForMonitor", |out| unsafe {
        (factory.v().for_monitor)(factory.0, monitor, &item_id, out)
    })?;

    Ok(item)
}

impl Wgc {
    pub(crate) fn new(area: Rect) -> Result<Self> {
        // Keep the apartment alive through item release, including open failures.
        let gpu = Gpu::new(WinRt::new()?)?;
        let item = monitor_item(&gpu._rt, area)?;
        Self::open(Rc::clone(&gpu), &item, area)
    }

    fn open<T>(gpu: Rc<Gpu>, item: &Com<T>, area: Rect) -> Result<Self> {
        let device = &gpu.device;
        let rt = &gpu._rt;
        let wrap: Get = unsafe { gpu._d3d.symbol(c"CreateDirect3D11DeviceFromDXGIDevice")? };
        let dxgi = device
            .query::<IUnknown_Vtbl>(GUID::from_u128(0x54ec77fa_1377_44e6_8c32_88fd5f44c84c))?;
        let inspectable =
            Com::<IInspectable_Vtbl>::new("CreateDirect3D11DeviceFromDXGIDevice", |out| unsafe {
                wrap(dxgi.0, out)
            })?;
        let direct = inspectable
            .query::<IInspectable_Vtbl>(GUID::from_u128(0xa37624ab_8d5f_4650_9d3e_9eae3d9bc670))?;
        let pools = rt.factory::<PoolFactory>(
            "Windows.Graphics.Capture.Direct3D11CaptureFramePool",
            GUID::from_u128(0x589b103f_6bbc_5df5_a991_02e28b3b66d5),
        )?;
        let size = Size {
            width: area.width as i32,
            height: area.height as i32,
        };
        let pool = Com::<Pool>::new("CreateFreeThreaded", |out| unsafe {
            (pools.v().free_threaded)(pools.0, direct.0, BGRA8 as i32, 2, size, out)
        })?;
        let session = Com::<CaptureSession>::new("CreateCaptureSession", |out| unsafe {
            (pool.v().session)(pool.0, item.0, out)
        })
        .inspect_err(|_| close(&pool))?;
        Ok(Self {
            session,
            pool,
            staging: None,
            size,
            gpu,
        })
    }

    pub(crate) fn start(&self) -> Result<()> {
        check(
            unsafe { (self.session.v().start)(self.session.0) },
            "StartCapture",
        )
    }

    fn next(&self, barrier: Option<i64>) -> Result<Option<Source>> {
        let mut raw = null_mut();
        check(
            unsafe { (self.pool.v().next)(self.pool.0, &mut raw) },
            "TryGetNextFrame",
        )?;
        if raw.is_null() {
            return Ok(None);
        }
        let checked = CheckedOut(unsafe { Com::<Frame>::from_raw(raw) });
        let frame = &checked.0;
        if let Some(minimum) = barrier {
            let mut time = TimeSpan::default();
            check(
                unsafe { (frame.v().time)(frame.0, &mut time) },
                "SystemRelativeTime",
            )?;
            if time.0 < minimum {
                return Ok(None);
            }
        }
        let mut size = self.size;
        check(
            unsafe { (frame.v().size)(frame.0, &mut size) },
            "ContentSize",
        )?;
        if size != self.size {
            return Err(Error::Invalid("Source dimensions changed during capture"));
        }
        let surface = Com::<IInspectable_Vtbl>::new("Surface", |out| unsafe {
            (frame.v().surface)(frame.0, out)
        })?;
        let access =
            surface.query::<DxgiAccess>(GUID::from_u128(0xa9b3d012_3df2_4ee3_b8d1_8695f457d3c1))?;
        let texture_id = GUID::from_u128(0x6f15aaf2_d208_4e89_9ab4_489535d34f9c);
        let texture = Com::<Texture>::new("GetInterface", |out| unsafe {
            (access.v().interface)(access.0, &texture_id, out)
        })?;
        let mut desc = TextureDesc::default();
        unsafe { (texture.v().desc)(texture.0, &mut desc) };
        if capture::protected_texture(desc.misc) {
            return Err(Error::Protected);
        }
        if desc.width != size.width as u32
            || desc.height != size.height as u32
            || desc.format != BGRA8
            || desc.mip_levels != 1
            || desc.array_size != 1
            || desc.sample[0] != 1
        {
            return Err(Error::Invalid("Unexpected WGC texture"));
        }
        Ok(Some(Source {
            texture,
            _frame: checked,
        }))
    }

    fn texture(&self, size: (u32, u32), staging: bool) -> Result<Com<Texture>> {
        let desc = TextureDesc {
            width: size.0,
            height: size.1,
            mip_levels: 1,
            array_size: 1,
            format: BGRA8,
            sample: [1, 0],
            // D3D11_USAGE_STAGING with CPU_ACCESS_READ, or a GPU render target.
            usage: if staging { 3 } else { 0 },
            bind: if staging { 0 } else { 0x20 },
            cpu_access: if staging { 0x20000 } else { 0 },
            misc: 0,
        };
        Com::new("CreateTexture2D", |out| unsafe {
            (self.gpu.device.v().texture_2d)(self.gpu.device.0, &desc, null_mut(), out)
        })
    }

    fn copy(
        &mut self,
        texture: &Com<Texture>,
        size: (u32, u32),
        pixels: &mut [u8],
        wait: Option<&Wait<'_>>,
    ) -> Result<()> {
        if size.0 == 0
            || size.1 == 0
            || size.0 > self.size.width as u32
            || size.1 > self.size.height as u32
        {
            return Err(Error::Invalid("Invalid WGC copy size"));
        }
        // A recorder keeps a single staging texture for the whole track.
        // Observations only stage the requested output (or a control strip).
        if self.staging.as_ref().is_none_or(|s| s.size != size) {
            self.staging = Some(Staging {
                texture: self.texture(size, true)?,
                size,
            });
        }
        let staging = &self.staging.as_ref().unwrap().texture;
        let context = &self.gpu.context;
        let region = [0, 0, 0, size.0, size.1, 1];
        unsafe {
            (context.v().copy_region)(context.0, staging.0, 0, 0, 0, 0, texture.0, 0, &region);
            // A one-shot session never calls Present. Submit this copy before
            // polling Map with DO_NOT_WAIT.
            if wait.is_some() {
                (context.v().flush)(context.0);
            }
        }
        let mut mapped = Mapped::default();
        loop {
            // Do not block a retiring observation on a busy GPU. A recording
            // keeps its original synchronous Map at the encoder's cadence.
            let flags = if wait.is_some() { 0x100000 } else { 0 };
            let hr = unsafe { (context.v().map)(context.0, staging.0, 0, 1, flags, &mut mapped) };
            if hr as u32 == 0x887a_000a
                && let Some(wait) = wait
            {
                wait.pause()?;
                continue;
            }
            check(hr, "Map")?;
            break;
        }
        let pitch = mapped.pitch as usize;
        // Map initialized the pixels, but not necessarily any row padding.
        // Use only the visible part of each of the staging texture's rows.
        let copied = !mapped.data.is_null()
            && pixels::copy_rows(pixels, pitch, size, |range| unsafe {
                Some(std::slice::from_raw_parts(
                    mapped.data.add(range.start),
                    range.len(),
                ))
            });
        unsafe { (context.v().unmap)(context.0, staging.0, 0) };
        if !copied {
            return Err(Error::Invalid("Invalid D3D11 mapping"));
        }
        Ok(())
    }

    /// Nonblocking pool poll for the recorder. An empty pool leaves its
    /// previous clean BGRA image untouched.
    pub(crate) fn read(&mut self, pixels: &mut [u8], size: (u32, u32)) -> Result<bool> {
        let Some(source) = self.next(None)? else {
            return Ok(false);
        };
        self.copy(&source.texture, size, pixels, None)?;
        Ok(true)
    }
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn QueryPerformanceCounter(count: *mut i64) -> i32;
    fn QueryPerformanceFrequency(frequency: *mut i64) -> i32;
}

fn barrier() -> Result<i64> {
    let (mut count, mut frequency) = (0, 0);
    if unsafe {
        QueryPerformanceFrequency(&mut frequency) == 0 || QueryPerformanceCounter(&mut count) == 0
    } {
        return Err(Error::Invalid("Performance counter unavailable"));
    }
    capture::qpc_barrier(count, frequency).ok_or(Error::Invalid("Invalid performance counter"))
}

struct Wait<'a> {
    deadline: Instant,
    read: Option<&'a capture::Read<'a>>,
}

impl Wait<'_> {
    fn check(&self) -> Result<()> {
        if self.read.is_some_and(capture::Read::retired) {
            return Err(Error::Retired);
        }
        if Instant::now() >= self.deadline {
            return Err(Error::Invalid("WGC delivered no fresh frame in time"));
        }
        Ok(())
    }

    fn pause(&self) -> Result<()> {
        self.check()?;
        thread::sleep(Duration::from_millis(1));
        Ok(())
    }
}

// Match the selected physical display, not the primary adapter. The default
// multi-monitor virtual desktop is a single GDI read, never a stretched first
// monitor or a collection of frames with different capture times.
fn use_gdi(area: Rect) -> Result<bool> {
    let handle = unsafe {
        MonitorFromPoint(
            POINT {
                x: area.x,
                y: area.y,
            },
            MONITOR_DEFAULTTONULL,
        )
    };
    if handle.is_null() {
        return Ok(true);
    }
    let monitor = super::monitor_info(handle).map_err(|_| Error::Invalid("Monitor unavailable"))?;
    if monitor.bounds != area {
        return Ok(true);
    }
    let string = |value: &[u16]| {
        String::from_utf16_lossy(value.split(|c| *c == 0).next().unwrap_or_default())
    };
    let mut device = DISPLAY_DEVICEW {
        cb: size_of::<DISPLAY_DEVICEW>() as u32,
        ..Default::default()
    };
    for index in 0.. {
        if unsafe { EnumDisplayDevicesW(null(), index, &mut device, 0) } == 0 {
            break;
        }
        if string(&device.DeviceName) == monitor.id {
            return Ok(device.StateFlags
                & (DISPLAY_DEVICE_MIRRORING_DRIVER | DISPLAY_DEVICE_REMOTE)
                != 0
                || capture::virtual_adapter(
                    &string(&device.DeviceString),
                    &string(&device.DeviceID),
                ));
        }
    }
    Ok(false)
}

// Confined to the observation thread. Recording and HUD calibration keep
// their independent devices. Never cache a session, pool, frame or pixel.
#[derive(Default)]
pub(super) struct Observations {
    items: Vec<(Rect, Com<IInspectable_Vtbl>)>,
    gpu: Option<Rc<Gpu>>,
    revision: Option<u64>,
}

impl Observations {
    pub(super) fn topology(&mut self, revision: u64) {
        if self.revision != Some(revision) {
            self.items.clear();
            self.revision = Some(revision);
        }
    }

    fn open(&mut self, area: Rect) -> Result<Wgc> {
        if self.gpu.is_none() {
            self.gpu = Some(Gpu::new(WinRt::new()?)?);
        }
        let gpu = self.gpu.as_ref().unwrap();
        let item = if let Some((_, item)) = self.items.iter().find(|(bounds, _)| *bounds == area) {
            item
        } else {
            let item = monitor_item(&gpu._rt, area)?;
            self.items.push((area, item));
            &self.items.last().unwrap().1
        };
        without_cursor(Wgc::open(Rc::clone(gpu), item, area)?)
    }

    pub(super) fn prepare(&mut self, area: Rect) -> Result<Option<Wgc>> {
        if use_gdi(area)? {
            return Ok(None);
        }
        match self.open(area) {
            Ok(source) => Ok(Some(source)),
            Err(e) => {
                self.failed(&e);
                if e.unsupported() { Ok(None) } else { Err(e) }
            }
        }
    }

    pub(super) fn failed(&mut self, error: &Error) {
        if matches!(error, Error::Retired | Error::Protected) {
            return;
        }
        self.items.clear();
        // Do not retry the current observation or relax capture policy.
        if error.device_lost() {
            self.gpu = None;
        }
    }

    pub(super) fn flush(&self) {
        if let Some(gpu) = &self.gpu {
            gpu.flush();
        }
    }
}

fn open_observation(area: Rect) -> Result<Wgc> {
    without_cursor(Wgc::new(area)?)
}

fn without_cursor(capture: Wgc) -> Result<Wgc> {
    // PointerState is carried separately, like the GDI reference.
    let cursor = capture
        .session
        .query::<Cursor>(GUID::from_u128(0x2c39ae40_7d2e_5044_804e_8b6799d4cf9e))?;
    check(
        unsafe { (cursor.v().set_enabled)(cursor.0, false) },
        "SetIsCursorCaptureEnabled",
    )?;
    Ok(capture)
}

/// A single window pool and readback texture survive between authorised reads.
/// The caller checks window identity, privacy and geometry before opening.
pub(super) struct WindowStream {
    capture: Wgc,
    started: bool,
}

impl WindowStream {
    pub(super) fn open(hwnd: HWND, area: Rect) -> Result<Self> {
        let gpu = Gpu::new(WinRt::new()?)?;
        let (item, size) = window_item(&gpu._rt, hwnd)?;
        if size.width <= 0
            || size.height <= 0
            || (size.width as u32, size.height as u32) != (area.width, area.height)
        {
            return Err(Error::Invalid("Window capture geometry not verified"));
        }
        let capture = without_cursor(Wgc::open(Rc::clone(&gpu), &item, area)?)?;
        Ok(Self {
            capture,
            started: false,
        })
    }

    pub(super) fn sample(
        &mut self,
        read: &capture::Read<'_>,
        current: impl Fn() -> bool,
    ) -> Result<Option<RgbaImage>> {
        if !current() || read.retired() {
            return Err(Error::Retired);
        }
        let minimum = barrier()?;
        if !self.started {
            self.capture.start()?;
            self.started = true;
        }
        let fresh_until = Instant::now() + Duration::from_millis(180);
        let source = loop {
            if !current() || read.retired() {
                return Err(Error::Retired);
            }
            if let Some(frame) = self.capture.next(Some(minimum))? {
                break frame;
            }
            if Instant::now() >= fresh_until {
                // Static windows need not produce a frame. Do not send a repeat.
                return Ok(None);
            }
            thread::sleep(Duration::from_millis(5));
        };
        let (w, h) = (
            self.capture.size.width as u32,
            self.capture.size.height as u32,
        );
        let ratio = (1920.0 / f64::from(w)).min(1080.0 / f64::from(h)).min(1.0);
        let output = (
            (f64::from(w) * ratio).round().max(1.0) as u32,
            (f64::from(h) * ratio).round().max(1.0) as u32,
        );
        let wait = Wait {
            deadline: Instant::now() + Duration::from_millis(500),
            read: Some(read),
        };
        let scaled = if (w, h) == output {
            None
        } else {
            Some(self.capture.scale(&source.texture, output)?)
        };
        let mut image = RgbaImage::new(output.0, output.1);
        wait.check()?;
        self.capture.copy(
            scaled.as_ref().unwrap_or(&source.texture),
            output,
            &mut image,
            Some(&wait),
        )?;
        if !current() || read.retired() {
            return Err(Error::Retired);
        }
        for pixel in image.as_chunks_mut::<4>().0 {
            pixel.swap(0, 2);
            pixel[3] = 255;
        }
        Ok(Some(image))
    }
}

/// Negotiate the backend before testing its exclusion proof. Only known
/// missing capabilities can select the reference path. No frames are queued
/// until after the caller checks the actual HWNDs under the reservation.
pub(crate) fn prepare(area: Rect) -> Result<Option<Wgc>> {
    if use_gdi(area)? {
        return Ok(None);
    }
    match open_observation(area) {
        Ok(capture) => Ok(Some(capture)),
        Err(error) if error.unsupported() => Ok(None),
        Err(error) => Err(error),
    }
}

impl Wgc {
    /// A calibration reads the top-left control strip without resizing it. A
    /// normal observation scales the full monitor, never the recorder's crop.
    pub(crate) fn observe(
        mut self,
        _guard: &CaptureGuard,
        output: (u32, u32),
        read: Option<&capture::Read<'_>>,
    ) -> Result<RgbaImage> {
        let wait = Wait {
            deadline: Instant::now() + Duration::from_secs(1),
            read,
        };
        wait.check()?;
        let minimum = barrier()?;
        self.start()?;
        let source = loop {
            wait.check()?;
            if let Some(source) = self.next(Some(minimum))? {
                break source;
            }
            wait.pause()?;
        };
        let native = (self.size.width as u32, self.size.height as u32);
        let scaled = if read.is_some() && native != output {
            match self.scale(&source.texture, output) {
                Ok(texture) => Some(texture),
                // A video processor can reject BGRA or odd sizes. Use the exact
                // same checked-out frame for the reference CPU resize.
                Err(error)
                    if error.unsupported()
                        || matches!(error, Error::Api(_, hr) if hr as u32 == 0x8007_0057) =>
                {
                    None
                }
                Err(error) => return Err(error),
            }
        } else {
            None
        };
        let size = if scaled.is_some() || read.is_none() {
            output
        } else {
            native
        };
        let mut frame = RgbaImage::new(size.0, size.1);
        self.copy(
            scaled.as_ref().unwrap_or(&source.texture),
            size,
            &mut frame,
            Some(&wait),
        )?;
        wait.check()?;
        for pixel in frame.as_chunks_mut::<4>().0 {
            pixel.swap(0, 2);
            pixel[3] = 255;
        }
        Ok(frame)
    }
}

// ID3D11VideoDevice / ID3D11VideoContext, d3d11.h. Both view descriptors
// occupy four UINTs, including the output view's Texture2DArray union arm.
type CreateView = unsafe extern "system" fn(Raw, Raw, Raw, *const [u32; 4], Out) -> i32;

#[repr(C)]
struct VideoDevice {
    base: IUnknown_Vtbl,
    decoder: usize,
    processor: unsafe extern "system" fn(Raw, Raw, u32, Out) -> i32,
    through_decoder_output: [usize; 3],
    input: CreateView,
    output: CreateView,
    enumerator: unsafe extern "system" fn(Raw, *const VideoDesc, Out) -> i32,
}

#[repr(C)]
struct VideoDesc {
    progressive: u32,
    input_rate: [u32; 2],
    input_size: [u32; 2],
    output_rate: [u32; 2],
    output_size: [u32; 2],
    usage: u32,
}

#[repr(C)]
#[derive(Default)]
struct VideoStream {
    enable: i32,
    output_index: u32,
    frame: u32,
    past: u32,
    future: u32,
    past_views: Out,
    input: Raw,
    future_views: Out,
    past_right: Out,
    right: Raw,
    future_right: Out,
}

#[repr(C)]
struct VideoContext {
    through_stream_rate: [usize; 30],
    source: unsafe extern "system" fn(Raw, Raw, u32, i32, *const [i32; 4]),
    destination: unsafe extern "system" fn(Raw, Raw, u32, i32, *const [i32; 4]),
    through_stereo: [usize; 5],
    auto_processing: unsafe extern "system" fn(Raw, Raw, u32, i32),
    through_stream_extension: [usize; 15],
    blt: unsafe extern "system" fn(Raw, Raw, Raw, u32, u32, *const VideoStream) -> i32,
}

impl Wgc {
    fn scale(&self, source: &Com<Texture>, output: (u32, u32)) -> Result<Com<Texture>> {
        let device = self
            .gpu
            .device
            .query::<VideoDevice>(GUID::from_u128(0x10ec4d5b_975a_4689_b9e4_d0aac30fe333))?;
        let context = self
            .gpu
            .context
            .query::<VideoContext>(GUID::from_u128(0x61f21c45_3c0e_4a74_9cea_67100d9ad5e4))?;
        let native = (self.size.width as u32, self.size.height as u32);
        let desc = VideoDesc {
            progressive: 0,
            input_rate: [1, 1],
            input_size: [native.0, native.1],
            output_rate: [1, 1],
            output_size: [output.0, output.1],
            usage: 0,
        };
        let formats = Com::<IUnknown_Vtbl>::new("CreateVideoProcessorEnumerator", |out| unsafe {
            (device.v().enumerator)(device.0, &desc, out)
        })?;
        let processor = Com::<IUnknown_Vtbl>::new("CreateVideoProcessor", |out| unsafe {
            (device.v().processor)(device.0, formats.0, 0, out)
        })?;
        // WGC can supply a shader-resource-only texture. A video input
        // requires a compatible bind flag, so copy on the GPU in that case.
        let mut info = TextureDesc::default();
        unsafe { (source.v().desc)(source.0, &mut info) };
        let copy;
        let input = if info.bind & 0x20 == 0 {
            copy = self.texture(native, false)?;
            unsafe { (self.gpu.context.v().copy_resource)(self.gpu.context.0, copy.0, source.0) };
            &copy
        } else {
            source
        };
        let target = self.texture(output, false)?;
        let input_view =
            Com::<IUnknown_Vtbl>::new("CreateVideoProcessorInputView", |out| unsafe {
                (device.v().input)(device.0, input.0, formats.0, &[0, 1, 0, 0], out)
            })?;
        let output_view =
            Com::<IUnknown_Vtbl>::new("CreateVideoProcessorOutputView", |out| unsafe {
                (device.v().output)(device.0, target.0, formats.0, &[1, 0, 0, 0], out)
            })?;
        let stream = VideoStream {
            enable: 1,
            input: input_view.0,
            ..Default::default()
        };
        unsafe {
            (context.v().source)(
                context.0,
                processor.0,
                0,
                1,
                &[0, 0, self.size.width, self.size.height],
            );
            (context.v().destination)(
                context.0,
                processor.0,
                0,
                1,
                &[0, 0, output.0 as i32, output.1 as i32],
            );
            (context.v().auto_processing)(context.0, processor.0, 0, 0);
            check(
                (context.v().blt)(context.0, processor.0, output_view.0, 0, 1, &stream),
                "VideoProcessorBlt",
            )?;
        }
        Ok(target)
    }
}

// WinRT and d3d11.h slot numbers, including IUnknown / IInspectable.
// Check the handwritten prefixes on every Windows test build.
#[cfg(test)]
const _: () = {
    use std::mem::offset_of;
    const SLOT: usize = size_of::<usize>();
    assert!(offset_of!(Frame, time) == 7 * SLOT);
    assert!(offset_of!(Texture, desc) == 10 * SLOT);
    assert!(offset_of!(Context, copy_region) == 46 * SLOT);
    assert!(offset_of!(Context, flush) == 111 * SLOT);
    assert!(offset_of!(VideoDevice, enumerator) == 10 * SLOT);
    assert!(offset_of!(VideoContext, blt) == 53 * SLOT);
    assert!(size_of::<VideoDesc>() == 40);
    assert!(size_of::<TimeSpan>() == 8);
};

#[cfg(test)]
#[test]
#[ignore = "requires an interactive Windows desktop with DWM and WGC"]
fn capture_modules_survive_repeated_session_teardown() {
    use windows_sys::Win32::System::LibraryLoader::{
        GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS, GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
        GetModuleHandleExW,
    };

    let area = super::enumerate_topology().unwrap().0[0].bounds;
    for _ in 0..8 {
        let capture = Wgc::new(area).unwrap();
        let factory = capture
            .gpu
            ._rt
            .factory::<ItemFactory>(
                "Windows.Graphics.Capture.GraphicsCaptureItem",
                GUID::from_u128(0x3628e81b_3cac_4c60_b7f4_23ce0e0c3356),
            )
            .unwrap();
        let address = factory.v().for_monitor as *const u16;
        let d3d = capture.gpu._d3d.0;
        drop(factory);
        drop(capture);
        let flags =
            GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT;
        for ptr in [address, d3d.cast_const().cast()] {
            let mut module = null_mut();
            // Probe the mapping without taking another loader reference.
            assert_ne!(unsafe { GetModuleHandleExW(flags, ptr, &mut module) }, 0);
        }
    }
}

// This is deliberately test-only: an HWND capture API must not be exposed to
// product callers until consent, sensitive-window policy and window binding are
// integrated. It never falls back to monitor or desktop capture.
#[cfg(all(test, target_arch = "x86_64"))]
mod owned_window_capture_test {
    use super::*;
    use std::sync::atomic::{AtomicU32, Ordering};
    use windows_sys::Win32::{
        Foundation::{HWND, LPARAM, LRESULT, RECT, WPARAM},
        System::{LibraryLoader::GetModuleHandleW, Threading::GetCurrentThreadId},
        UI::WindowsAndMessaging::*,
    };

    const _: () = {
        assert!(size_of::<usize>() == 8);
        assert!(std::mem::offset_of!(ItemFactory, for_window) == 3 * 8);
        assert!(std::mem::offset_of!(Item, size) == 7 * 8);
        assert!(size_of::<Size>() == 8);
    };

    const RED: u32 = 0x0000_00e4; // COLORREF: RGB(228,0,0)
    const BLUE: u32 = 0x00e4_0000; // COLORREF: RGB(0,0,228)
    static COLOR: AtomicU32 = AtomicU32::new(RED);
    static PAINT_RED: AtomicU32 = AtomicU32::new(0);
    static PAINT_BLUE: AtomicU32 = AtomicU32::new(0);
    static PAINT_ERROR: AtomicU32 = AtomicU32::new(0);

    unsafe extern "system" fn window_proc(
        hwnd: HWND,
        message: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        match message {
            WM_TIMER if wparam == 1 => {
                unsafe {
                    KillTimer(hwnd, 1);
                }
                COLOR.store(BLUE, Ordering::SeqCst);
                unsafe {
                    InvalidateRect(hwnd, null(), 0);
                }
                0
            }
            WM_PAINT => {
                let mut paint = PAINTSTRUCT::default();
                let dc = unsafe { BeginPaint(hwnd, &mut paint) };
                let color = COLOR.load(Ordering::SeqCst);
                let brush = unsafe { CreateSolidBrush(color) };
                // This marker is deep inside the client, away from any edge or
                // non-client area. The rest of the window is never sampled.
                let marker = RECT {
                    left: 64,
                    top: 64,
                    right: 224,
                    bottom: 160,
                };
                let ok = !dc.is_null()
                    && !brush.is_null()
                    && unsafe { FillRect(dc, &marker, brush) } != 0;
                if !brush.is_null() {
                    unsafe {
                        DeleteObject(brush);
                    }
                }
                let ended = unsafe { EndPaint(hwnd, &paint) } != 0;
                if ok && ended {
                    if color == RED {
                        PAINT_RED.fetch_add(1, Ordering::SeqCst);
                    } else {
                        PAINT_BLUE.fetch_add(1, Ordering::SeqCst);
                    }
                } else {
                    PAINT_ERROR.store(1, Ordering::SeqCst);
                }
                0
            }
            _ => unsafe { DefWindowProcW(hwnd, message, wparam, lparam) },
        }
    }

    struct Fixture {
        hwnd: HWND,
        instance: HMODULE,
    }
    impl Drop for Fixture {
        fn drop(&mut self) {
            unsafe {
                if IsWindow(self.hwnd) != 0 {
                    DestroyWindow(self.hwnd);
                }
                UnregisterClassW(w!("RustDive.WgcOwnedFixture"), self.instance);
            }
        }
    }
    impl Fixture {
        fn new() -> Self {
            COLOR.store(RED, Ordering::SeqCst);
            PAINT_RED.store(0, Ordering::SeqCst);
            PAINT_BLUE.store(0, Ordering::SeqCst);
            PAINT_ERROR.store(0, Ordering::SeqCst);
            let instance = unsafe { GetModuleHandleW(null()) };
            assert!(!instance.is_null());
            let class = WNDCLASSW {
                lpfnWndProc: Some(window_proc),
                hInstance: instance,
                lpszClassName: w!("RustDive.WgcOwnedFixture"),
                ..Default::default()
            };
            assert_ne!(
                unsafe { RegisterClassW(&class) },
                0,
                "fixture class registration failed"
            );
            let hwnd = unsafe {
                CreateWindowExW(
                    // CreateForWindow rejects WS_EX_NOACTIVATE on this host.
                    // Use normal app-window styles and show it without activating.
                    0,
                    class.lpszClassName,
                    w!("RustDive WGC test"),
                    WS_OVERLAPPEDWINDOW,
                    100,
                    100,
                    320,
                    240,
                    null_mut(),
                    null_mut(),
                    instance,
                    null(),
                )
            };
            if hwnd.is_null() {
                unsafe {
                    UnregisterClassW(class.lpszClassName, instance);
                }
                panic!("fixture creation failed: {}", io::Error::last_os_error());
            }
            let fixture = Self { hwnd, instance };
            fixture.check_owned();
            unsafe {
                ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            }
            assert_ne!(unsafe { GetForegroundWindow() }, hwnd);
            fixture
        }
        fn check_owned(&self) {
            let mut pid = 0;
            assert_ne!(unsafe { IsWindow(self.hwnd) }, 0, "fixture HWND closed");
            let thread = unsafe { GetWindowThreadProcessId(self.hwnd, &mut pid) };
            assert_eq!(pid, std::process::id(), "fixture HWND owner changed");
            assert_eq!(
                thread,
                unsafe { GetCurrentThreadId() },
                "fixture thread changed"
            );
        }
        fn pump(&self) {
            self.check_owned();
            let mut message = MSG::default();
            // Filter to this owned HWND; never dispatch other windows' messages.
            while unsafe { PeekMessageW(&mut message, self.hwnd, 0, 0, PM_REMOVE) } != 0 {
                unsafe {
                    TranslateMessage(&message);
                    DispatchMessageW(&message);
                }
            }
            self.check_owned();
            assert_eq!(
                PAINT_ERROR.load(Ordering::SeqCst),
                0,
                "fixture paint failed"
            );
        }
    }

    fn item_for_owned_window(rt: &WinRt, fixture: &Fixture) -> (Com<Item>, Size) {
        fixture.check_owned();
        let (item, size) = window_item(rt, fixture.hwnd).unwrap();
        fixture.check_owned();
        assert!(size.width > 0 && size.height > 0 && size.width <= 4096 && size.height <= 4096);
        (item, size)
    }

    #[test]
    #[ignore = "requires an interactive Windows desktop, DWM and hardware WGC; run alone"]
    fn owned_window_wgc_captures_two_painted_pulses_in_one_session() {
        let _dpi = super::super::PhysicalPixels::enter().unwrap();
        let fixture = Fixture::new();
        let gpu = Gpu::new(WinRt::new().unwrap()).unwrap();
        let (item, size) = item_for_owned_window(&gpu._rt, &fixture);
        let dimensions = (size.width as u32, size.height as u32);
        let area = Rect {
            x: 0,
            y: 0,
            width: dimensions.0,
            height: dimensions.1,
        };
        let mut capture = without_cursor(Wgc::open(Rc::clone(&gpu), &item, area).unwrap()).unwrap();
        capture.start().unwrap();
        let mut frame = vec![0u8; dimensions.0 as usize * dimensions.1 as usize * 4];
        let mut observed = [Vec::new(), Vec::new()];
        let deadline = Instant::now() + Duration::from_secs(12);
        let mut frames = 0;
        let mut phase = 0;
        let mut timer_started = false;
        while Instant::now() < deadline && frames < 600 && phase < 2 {
            fixture.pump();
            let painted = if phase == 0 { &PAINT_RED } else { &PAINT_BLUE };
            fixture.check_owned();
            if capture.read(&mut frame, dimensions).unwrap() {
                frames += 1;
                // Read supplies BGRA. Require a sizeable exact-color client
                // marker AND an independent completed WM_PAINT witness.
                let expected: [u8; 3] = if phase == 0 { [0, 0, 228] } else { [228, 0, 0] };
                let width = dimensions.0 as usize;
                let height = dimensions.1 as usize;
                let matched = frame
                    .as_chunks::<4>()
                    .0
                    .iter()
                    .enumerate()
                    .filter(|(i, p)| {
                        let (x, y) = (i % width, i / width);
                        x >= width / 4
                            && x < width * 3 / 4
                            && y >= height / 4
                            && y < height * 3 / 4
                            && p[..3] == expected
                    })
                    .count();
                if painted.load(Ordering::SeqCst) > 0 && matched >= 2000 {
                    observed[phase] = frame.clone();
                    phase += 1;
                    if phase == 1 {
                        fixture.check_owned();
                        assert_ne!(unsafe { SetTimer(fixture.hwnd, 1, 250, None) }, 0);
                        timer_started = true;
                    }
                }
            }
            thread::sleep(Duration::from_millis(5));
        }
        assert!(
            timer_started && phase == 2,
            "missing painted pulse(s): phase={phase}, frames={frames}"
        );
        assert!(observed[0] != observed[1], "captured frames did not change");
        fixture.check_owned();
        // Explicit ordering: session/pool and item are gone before HWND and
        // apartment teardown, including on unwind via local drop order.
        drop(capture);
        drop(item);
        gpu.flush();
        drop(gpu);
        drop(fixture);
    }

    #[test]
    #[ignore = "requires an interactive Windows desktop, DWM and hardware WGC; run alone"]
    fn persistent_wgc_reads_twenty_owned_paints_and_retires() {
        use std::sync::{Arc, mpsc};
        use tokio_util::sync::CancellationToken;

        const PULSES: u32 = 20;
        // Each request uses a unique marker, so a repeated frame cannot pass.
        let marker = |pulse| RED - pulse;
        let (ready, window) = mpsc::channel();
        let (paint, requests) = mpsc::channel();
        let painted = Arc::new(AtomicU32::new(0));
        let done = painted.clone();
        let painter = thread::spawn(move || {
            let _dpi = super::super::PhysicalPixels::enter().unwrap();
            let fixture = Fixture::new();
            let bounds = super::super::focus::visible_frame_bounds(&format!("{:p}", fixture.hwnd))
                .expect("physical DWM frame bounds");
            ready.send((fixture.hwnd as usize, bounds)).unwrap();
            let mut next = None;
            loop {
                fixture.pump();
                match requests.try_recv() {
                    Ok(pulse) => next = Some((pulse, Instant::now() + Duration::from_millis(25))),
                    Err(mpsc::TryRecvError::Empty) => {}
                    Err(mpsc::TryRecvError::Disconnected) => break,
                }
                if let Some((pulse, due)) = next
                    && Instant::now() >= due
                {
                    fixture.check_owned();
                    COLOR.store(marker(pulse), Ordering::SeqCst);
                    unsafe {
                        InvalidateRect(fixture.hwnd, null(), 0);
                    }
                    fixture.pump();
                    done.store(pulse, Ordering::SeqCst);
                    next = None;
                }
                thread::sleep(Duration::from_millis(2));
            }
        });
        let (handle, bounds) = window.recv_timeout(Duration::from_secs(4)).unwrap();
        let mut capture = WindowStream::open(handle as HWND, bounds).unwrap();
        let captures = capture::Captures::default();
        let token = CancellationToken::new();
        let read = captures.begin_with_cancel(Some(token.clone()));
        let mut elapsed = Vec::new();
        for pulse in 1..=PULSES {
            let start = Instant::now();
            paint.send(pulse).unwrap();
            loop {
                assert!(
                    start.elapsed() < Duration::from_secs(3),
                    "missed owned paint {pulse}"
                );
                let Some(frame) = capture.sample(&read, || true).unwrap() else {
                    continue;
                };
                let expected = [marker(pulse) as u8, 0, 0, 255];
                let center = frame.get_pixel(frame.width() / 2, frame.height() / 2);
                if center.0 == expected && painted.load(Ordering::SeqCst) == pulse {
                    elapsed.push(start.elapsed().as_secs_f64() * 1_000.0);
                    break;
                }
            }
        }
        let start = Instant::now();
        assert!(matches!(
            capture.sample(&read, || false),
            Err(Error::Retired)
        ));
        let pin_retired_ms = start.elapsed().as_secs_f64() * 1_000.0;
        token.cancel();
        assert!(matches!(
            capture.sample(&read, || true),
            Err(Error::Retired)
        ));
        assert!(!captures.idle());
        drop(capture);
        drop(read);
        assert!(captures.idle());
        drop(paint);
        painter.join().unwrap();
        elapsed.sort_by(f64::total_cmp);
        println!(
            "owned_paint_to_frame_ms count={} p50={:.2} p95={:.2} max={:.2} pin_refusal_ms={:.3}",
            elapsed.len(),
            elapsed[9],
            elapsed[18],
            elapsed[19],
            pin_retired_ms
        );
    }
}

#[cfg(test)]
mod observation_tests {
    use super::*;

    #[test]
    fn loss_codes_are_distinct_from_access_denied_and_cancelled() {
        for hr in [0x887a_0005u32, 0x887a_0006, 0x887a_0007, 0x887a_0020] {
            assert!(Error::Api("device", hr as i32).device_lost());
        }
        assert!(!Error::Api("access", 0x8007_0005u32 as i32).device_lost());
        assert!(!Error::Retired.device_lost());
        assert!(!Error::Protected.device_lost());
    }

    fn cycle(cache: &mut Observations, area: Rect) {
        let capture = cache.prepare(area).unwrap().expect("hardware WGC required");
        drop(capture);
        cache.flush();
    }

    #[test]
    #[ignore = "run alone on an interactive Windows desktop with hardware WGC"]
    fn one_shot_pool_teardown_keeps_process_handles_bounded() {
        use windows_sys::Win32::System::Threading::{GetCurrentProcess, GetProcessHandleCount};

        fn handles() -> u32 {
            let mut count = 0;
            // SAFETY: the current-process pseudo-handle is valid for this call.
            assert_ne!(
                unsafe { GetProcessHandleCount(GetCurrentProcess(), &mut count) },
                0
            );
            count
        }

        let (monitors, revision) = super::super::enumerate_topology().unwrap();
        let area = monitors[0].bounds;
        let mut cache = Observations::default();
        cache.topology(revision);
        for _ in 0..8 {
            cycle(&mut cache, area);
        }
        thread::sleep(Duration::from_millis(300));
        let warm = handles();
        for _ in 0..64 {
            cycle(&mut cache, area);
        }
        thread::sleep(Duration::from_millis(300));
        let end = handles();
        // Allow background driver activity but catch even one handle per pool.
        assert!(
            end <= warm + 16,
            "process handles grew from {warm} to {end}"
        );
    }

    #[test]
    #[ignore = "requires hardware WGC on an interactive Windows desktop"]
    fn reuses_device_and_item_but_not_session_or_pool() {
        let (monitors, revision) = super::super::enumerate_topology().unwrap();
        let area = monitors[0].bounds;
        let mut cache = Observations::default();
        cache.topology(revision);
        cycle(&mut cache, area);
        let gpu = Rc::downgrade(cache.gpu.as_ref().unwrap());
        let item = cache.items[0].1.0;
        for _ in 0..32 {
            cache.topology(revision);
            cycle(&mut cache, area);
            assert_eq!(cache.items.len(), 1);
            assert_eq!(cache.items[0].1.0, item);
            assert_eq!(gpu.strong_count(), 1);
        }
        cache.failed(&Error::Retired);
        cache.failed(&Error::Protected);
        assert_eq!(cache.items.len(), 1);
        cache.topology(revision.wrapping_add(1));
        assert!(cache.items.is_empty());
        cycle(&mut cache, area);
        assert_eq!(gpu.strong_count(), 1);
        cache.failed(&Error::Api("Map", 0x887a_0005u32 as i32));
        assert!(cache.items.is_empty());
        assert_eq!(gpu.strong_count(), 0);
        cycle(&mut cache, area);
        assert_eq!(cache.items.len(), 1);
    }

    #[test]
    #[ignore = "requires hardware WGC on an interactive Windows desktop"]
    fn sequential_observations_read_frames_from_distinct_sessions_and_pools() {
        const IUNKNOWN: GUID = GUID::from_u128(0x00000000_0000_0000_c000_000000000046);

        let _pixels = super::super::PhysicalPixels::enter().unwrap();
        let (monitors, revision) = super::super::enumerate_topology().unwrap();
        let area = monitors
            .iter()
            .find(|monitor| monitor.primary)
            .unwrap()
            .bounds;
        let output = (area.width, area.height);
        let mut cache = Observations::default();
        cache.topology(revision);
        let guard = super::super::reserve_clean_capture().unwrap();

        let mut observe = || {
            let capture = cache.prepare(area).unwrap().expect("hardware WGC required");
            let session = capture.session.query::<IUnknown_Vtbl>(IUNKNOWN).unwrap();
            let pool = capture.pool.query::<IUnknown_Vtbl>(IUNKNOWN).unwrap();
            let frame = capture
                .observe(&guard, output, None)
                .expect("fresh WGC frame");
            assert_eq!(frame.dimensions(), output);
            cache.flush();
            (session, pool)
        };

        // Observe consumes and closes each capture. Keep the first COM
        // identities alive so their addresses cannot be reused for the second.
        let (first_session, first_pool) = observe();
        let (second_session, second_pool) = observe();
        assert_ne!(first_session.0, second_session.0, "WGC session reused");
        assert_ne!(first_pool.0, second_pool.0, "WGC frame pool reused");
    }
}
