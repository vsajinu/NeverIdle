' Starts NeverIdle with no command window at all.
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
sh.CurrentDirectory = fs.GetParentFolderName(WScript.ScriptFullName)
' 0 = hidden window, True = wait for it to finish
If sh.Run("python -m pip install --quiet --disable-pip-version-check -r requirements.txt", 0, True) <> 0 Then
    MsgBox "Could not install the pinned packages. Check that Python 3.11 or newer is installed and run python -m pip install -r requirements.txt for details.", 16, "NeverIdle"
    WScript.Quit 1
End If
sh.Run "pythonw rejoiner_gui.py", 0, False
