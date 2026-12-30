# To do

## Known limits
- Deleting an account can't be undone
- Recurring entries appear when someone opens the budget, because the server can't read encrypted data on its own
- Removing a member from a shared budget doesn't change its encryption key
- Browser behavior isn't covered by the automated tests, only the server

## Ideas
- Save receipts automatically when nothing is new or inconsistent (off by default)
- Basic receipt reading without AI (Tesseract), so scanning works for people without Ollama
- One-command install with Docker Compose, with an optional Ollama service
