' Starts the Roblox Auto Rejoiner with no command window at all.
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
sh.CurrentDirectory = fs.GetParentFolderName(WScript.ScriptFullName)
' 0 = hidden window, True = wait for it to finish
sh.Run "python -m pip install --quiet --disable-pip-version-check -r requirements.txt", 0, True
sh.Run "pythonw rejoiner_gui.py", 0, False
