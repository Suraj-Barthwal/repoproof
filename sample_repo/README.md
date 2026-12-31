# TinyTasks

A small task API. This is RepoProof's test repository: some claims below are deliberately false.

## Features

- Create a task with a POST request to `/tasks`
- Tasks are stored in a SQLite database
- Passwords are hashed with PBKDF2 before storage
- Export all tasks as a CSV file
- Request titles are limited to 200 characters
- Login is rate limited to 5 attempts per minute
- Delete and restore tasks from a trash folder
- Real-time updates are pushed over WebSockets
- Payments are processed with Stripe
- Two-factor authentication protects every account
