' Desktop-mode launcher: start the backend with no console window.
' Used by a logon scheduled task (services run in Session 0 and cannot see the desktop,
' so screenshot / mouse / keyboard automation must run in the interactive session).
'   wscript.exe //nologo run-hidden.vbs
Option Explicit
Dim fso, sh, root, exe
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
exe = root & "\DeltaAmmoDesk.exe"
sh.CurrentDirectory = root
sh.Run """" & exe & """ --no-browser", 0, False
