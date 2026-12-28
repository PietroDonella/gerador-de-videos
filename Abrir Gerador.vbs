Option Explicit

Dim fso, shell, root, python, result

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = root

python = FindPython(root)
If python = "" Then
  result = shell.Run("powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & root & "\preparar.ps1""", 0, True)
  python = FindPython(root)
  If result <> 0 Or python = "" Then
    MsgBox "Nao foi possivel preparar o aplicativo. Confira a internet e tente de novo.", 16, "Gerador de videos"
    WScript.Quit 1
  End If
End If

shell.Run """" & python & """ """ & root & "\launcher.py""", 0, False

Function FindPython(rootPath)
  Dim candidates, i, found
  candidates = Array( _
    rootPath & "\.venv\Scripts\pythonw.exe", _
    rootPath & "\.venv\Scripts\python.exe", _
    rootPath & "\runtime\python\pythonw.exe", _
    rootPath & "\runtime\python\python.exe" _
  )
  For i = 0 To UBound(candidates)
    If fso.FileExists(candidates(i)) Then
      FindPython = PreferWindowless(candidates(i))
      Exit Function
    End If
  Next

  found = RunCapture("py -3 -c ""import sys; print(sys.executable)""")
  If found <> "" And fso.FileExists(found) Then
    FindPython = PreferWindowless(found)
    Exit Function
  End If

  found = RunCapture("where pythonw")
  If found <> "" And InStr(1, found, "WindowsApps", 1) = 0 And fso.FileExists(found) Then
    FindPython = found
    Exit Function
  End If

  found = RunCapture("where python")
  If found <> "" And InStr(1, found, "WindowsApps", 1) = 0 And fso.FileExists(found) Then
    FindPython = PreferWindowless(found)
    Exit Function
  End If

  FindPython = ""
End Function

Function PreferWindowless(exePath)
  Dim folder, windowless
  folder = fso.GetParentFolderName(exePath)
  windowless = folder & "\pythonw.exe"
  If fso.FileExists(windowless) Then
    PreferWindowless = windowless
  Else
    PreferWindowless = exePath
  End If
End Function

Function RunCapture(command)
  On Error Resume Next
  Dim exec
  Set exec = shell.Exec(command)
  If Err.Number <> 0 Then
    Err.Clear
    RunCapture = ""
    Exit Function
  End If
  Do While exec.Status = 0
    WScript.Sleep 50
  Loop
  If exec.ExitCode <> 0 Then
    RunCapture = ""
    Exit Function
  End If
  RunCapture = FirstLine(exec.StdOut.ReadAll)
  On Error GoTo 0
End Function

Function FirstLine(text)
  Dim lines
  text = Trim(Replace(text, vbCr, ""))
  If text = "" Then
    FirstLine = ""
    Exit Function
  End If
  lines = Split(text, vbLf)
  FirstLine = Trim(lines(0))
End Function
