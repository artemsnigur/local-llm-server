# Runs in the logged-on user's session (task "llm-input-helper", at logon).
# Every 10 s writes the seconds since the last key press or mouse move, and the time, to state\input.txt.
# It records no keys. A service cannot see this value, so the controller needs this helper.
Add-Type @'
using System; using System.Runtime.InteropServices;
public static class Idle {
  [StructLayout(LayoutKind.Sequential)] struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
  [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUTINFO p);
  public static uint Seconds() { var i = new LASTINPUTINFO(); i.cbSize = (uint)Marshal.SizeOf(i); GetLastInputInfo(ref i); return ((uint)Environment.TickCount - i.dwTime) / 1000; }
}
'@
New-Item -ItemType Directory -Force "$PSScriptRoot\state" | Out-Null
while ($true) {
  "$([Idle]::Seconds()) $([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())" | Set-Content "$PSScriptRoot\state\input.txt" -Encoding ascii
  Start-Sleep 10
}
