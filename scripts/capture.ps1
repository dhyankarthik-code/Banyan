$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms,System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class W {
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr hAfter, int x, int y, int cx, int cy, uint flags);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L,T,R,B; }
}
"@

$h = (Get-Process cf-software).MainWindowHandle
if (-not $h) { Write-Host 'No cf-software window found'; exit 1 }

[W]::SetWindowPos($h, [IntPtr]::new(-1), 0,0,0,0, 0x0003) | Out-Null
[W]::SetForegroundWindow($h) | Out-Null
Start-Sleep -Milliseconds 600

$root = [System.Windows.Automation.AutomationElement]::FromHandle($h)
$cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, 'Start session')
$btn = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)

if (-not $btn) {
    Write-Host 'BTN_NOT_FOUND - tree may not be ready or already in session'
} else {
    Write-Host "Start session at $($btn.Current.BoundingRectangle)"
    $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Host 'invoked'
}

Start-Sleep -Seconds 8
$r = New-Object W+RECT
[W]::GetWindowRect($h, [ref]$r) | Out-Null
$w = $r.R - $r.L
$he = $r.B - $r.T
if ($w -le 0 -or $he -le 0) { Write-Host 'INVALID_SIZE'; exit 1 }

$bmp = New-Object System.Drawing.Bitmap $w, $he
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($r.L, $r.T, 0, 0, $bmp.Size)
$out = 'cf-window-final-soundcard.png'
$bmp.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose()
$bmp.Dispose()

[W]::SetWindowPos($h, [IntPtr]::new(-2), 0,0,0,0, 0x0003) | Out-Null
Write-Host "saved $out (${w}x${he})"
