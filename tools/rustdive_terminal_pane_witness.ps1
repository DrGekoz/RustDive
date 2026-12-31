param(
    [Parameter(Mandatory = $true)][long]$NativeHandle,
    [Parameter(Mandatory = $true)][int]$Owner,
    [Parameter(Mandatory = $true)][string]$Expected,
    [Parameter(Mandatory = $true)][string]$Absent
)
$ErrorActionPreference = 'Stop'
$script:Markers = @{}
function Mark([string]$Stage) {
    if (!$script:Markers.ContainsKey($Stage)) {
        $script:Markers[$Stage] = $true
        [Console]::Out.WriteLine('RD-STAGE:' + $Stage)
        [Console]::Out.Flush()
    }
}
Mark 'powershell-started'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Mark 'assemblies-loaded'
$info = [ordered]@{
    owner_matches = $false; matches = 0; focused_matches = 0; runtime_id_present = $false;
    exact_text_matches = $false; exact_pane_input_surface = $false; complete = $false
}
try {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$NativeHandle)
    if ($null -eq $root -or $root.Current.ProcessId -ne $Owner -or $root.Current.NativeWindowHandle -ne $NativeHandle) {
        throw 'unbound automation root'
    }
    $info.owner_matches = $true
    Mark 'root-bound'
    $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
    $pending = [System.Collections.Generic.Queue[System.Windows.Automation.AutomationElement]]::new()
    $pending.Enqueue($root)
    $visited = 0
    $negative = $false
    while ($pending.Count -gt 0 -and $visited -lt 96) {
        $el = $pending.Dequeue()
        $visited += 1
        if ($el.Current.ProcessId -ne $Owner) { continue }
        Mark 'tree-walk'
        $child = $walker.GetFirstChild($el)
        while ($null -ne $child -and ($visited + $pending.Count) -lt 96) {
            $pending.Enqueue($child)
            $child = $walker.GetNextSibling($child)
        }
        if ($null -ne $child) { throw 'window tree exceeded witness limit' }
        if ($el.Current.IsPassword -or $el.Current.IsOffscreen) { continue }
        $pattern = $null
        if (!$el.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) { continue }
        Mark 'text-pattern-bound'
        $ranges = $pattern.GetVisibleRanges()
        Mark 'visible-ranges-read'
        if ($ranges.Count -gt 32) { throw 'too many visible ranges' }
        $positive = $false
        foreach ($range in $ranges) {
            $visible = $range.GetText(4097)
            if ($visible.Length -gt 4096) { throw 'visible range exceeded witness limit' }
            foreach ($line in ($visible -split '\r\n|\r|\n')) {
                $literal = $line.TrimEnd(' ')
                if ($literal -ceq $Expected) { $positive = $true }
                if ($literal -ceq $Absent) { $negative = $true }
            }
        }
        if (!$positive) { continue }
        $info.matches += 1
        if ($el.Current.HasKeyboardFocus -and $el.Current.IsEnabled) {
            $info.focused_matches += 1
            $info.runtime_id_present = $el.GetRuntimeId().Length -gt 0
            $focus = [System.Windows.Automation.AutomationElement]::FocusedElement
            # Compare native UIA identity; the pane is not assumed to be an Edit control.
            $info.exact_pane_input_surface = $null -ne $focus -and $focus.Equals($el)
            Mark 'focused-element-read'
        }
    }
    $info.complete = $pending.Count -eq 0
    $info.exact_text_matches = $info.matches -eq 1 -and !$negative
} catch {
    # Deliberately omit provider/exception strings, names and window text from the receipt.
    $info.complete = $false
}
Mark 'witness-finished'
$info | ConvertTo-Json -Compress
