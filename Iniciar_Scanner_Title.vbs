Set WinScriptHost = CreateObject("WScript.Shell")
' Roda o CMD em background, define Prioridade Alta (/high) e chama o organizador.py
WinScriptHost.Run "cmd /c start /high /b pythonw.exe " & Chr(34) & "C:\scanner\organizador.py" & Chr(34), 0
Set WinScriptHost = Nothing