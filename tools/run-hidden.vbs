Option Explicit
Dim sh, root
Set sh = CreateObject("WScript.Shell")
root = "C:\Users\luoji\Desktop\项目文件\倒子弹助手"
sh.CurrentDirectory = root
sh.Run """C:\Users\luoji\Desktop\项目文件\倒子弹助手\.venv\Scripts\pythonw.exe"" -m app.main --no-browser", 0, False
