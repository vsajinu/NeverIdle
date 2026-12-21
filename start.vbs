' Starts NeverIdle with no command window at all.
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
sh.CurrentDirectory = fs.GetParentFolderName(WScript.ScriptFullName)
sh.Run "pythonw desktop\rejoiner_gui.py --ensure-packages", 0, False
