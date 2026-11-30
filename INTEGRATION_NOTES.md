# Biblio platform integration — Stage 6

This branch is a staging branch created from the current `main`, not from the Render production branch.

## Staged game components
- Chess API and browser client
- Bunker Online API, card pools, rules, and browser assets
- D&D solo scenario engine and theme stylesheet
- Python test modules for chess, Bunker Online, and D&D
- Docker image inputs and runtime dependencies for chess/image processing

## Required before this branch is deployable
The game modules are staged but are not yet wired into the current `main` server. The next integration pass must reconcile the game API dispatchers, MongoDB indexes and SQLite schema with the newer social/library/reviews/photographer code in `main`. The game navigation and client bootstrap must then be ported without replacing the newer homepage, account, photographer, author, or reading workflows.

Do not deploy this branch to the production Render service until the server/API integration, full test suite, JavaScript checks, and Docker build pass.
