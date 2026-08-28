# Start Job Submission Service
Start-Process -FilePath "cmd.exe" -ArgumentList "/c title Job Submission Service && npm run dev" -WorkingDirectory ".\services\job-submission-service"

# Start Outbox Publisher
Start-Process -FilePath "cmd.exe" -ArgumentList "/c title Outbox Publisher && npm run dev" -WorkingDirectory ".\services\outbox-publisher"

# Start Python Job Worker
Start-Process -FilePath "powershell" -ArgumentList "-NoExit -Command `"cd .\services\job-worker; .\venv\Scripts\activate; python src\main.py`"" -WorkingDirectory "." -WindowStyle Normal

Write-Host "All 3 local services have been started in separate windows!"
