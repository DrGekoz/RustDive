param([Parameter(Mandatory=$true)][long]$WindowHandle,
      [Parameter(Mandatory=$true)][int]$OwnerPid,
      [Parameter(Mandatory=$true)][string]$Heading,
      [Parameter(Mandatory=$true)][string]$LinkName)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$WindowHandle)
if ($null -eq $root -or $root.Current.ProcessId -ne $OwnerPid) { throw 'window ownership mismatch' }
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$headings = 0; $focusedLinks = 0; $addresses = @()
foreach ($element in $all) {
    try {
        $current = $element.Current
        if ($current.IsOffscreen) { continue }
        $rect = $current.BoundingRectangle
        if ($rect.Width -le 0 -or $rect.Height -le 0) { continue }
        if ($current.Name -eq $Heading -and $current.ControlType -eq [System.Windows.Automation.ControlType]::Text) { $headings++ }
        if ($current.Name -eq $LinkName -and $current.ControlType -eq [System.Windows.Automation.ControlType]::Hyperlink -and $current.HasKeyboardFocus) { $focusedLinks++ }
        if ($current.ControlType -eq [System.Windows.Automation.ControlType]::Edit) {
            $pattern = $null
            if ($element.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
                $value = $pattern.Current.Value
                if ($value -and ($value.StartsWith('file:', [StringComparison]::OrdinalIgnoreCase) -or $value -match '^[A-Za-z]:\\')) { $addresses += $value }
            }
        }
    } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
}
@{ heading_count = $headings; focused_link_count = $focusedLinks; address_values = @($addresses) } | ConvertTo-Json -Compress
