Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = appDir
pythonw = WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Python\bin\pythonw.exe")
If Not fso.FileExists(pythonw) Then
    pythonw = "pythonw.exe"
End If
WshShell.Run """" & pythonw & """ """ & appDir & "\run_app.py""", 0, False
