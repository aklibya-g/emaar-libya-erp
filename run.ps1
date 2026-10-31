$env:FLASK_APP = "src.web.app:create_app"
Set-Location $PSScriptRoot
C:\windows\py.exe -m flask run --host=0.0.0.0 --port=5000 --debug
