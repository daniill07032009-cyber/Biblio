# Biblio platform integration — Stage 6

This branch is a staging branch created from the current `main`, not from the Render production branch.

## Integrated in this pass
- Chess API dispatch is connected to both MongoDB and SQLite.
- SQLite chess-room persistence schema and indexes are created.
- MongoDB chess and Bunker Online room indexes are created.
- Bunker Online API dispatch is connected to MongoDB-backed Biblio accounts.
- D&D solo scenario engine and story endpoint are connected to MongoDB and SQLite.
- D&D room creation now stores game mode, scenario, and initial story state.
- Game API responses expose D&D mode/story state and combat state.
- The current frontend game section now includes D&D solo-mode selection and solo story progression UI.
- Chess client loading is wired into the current Biblio game page and waits for the module before initialization.
- Docker image includes the game modules and static assets; runtime dependencies include python-chess and Pillow.

## Preserved from current main
The current `main` remains the base for the newer social graph, notifications, book library, reviews, author pages, photographer profiles/feed, account settings, and existing reading workflows. This branch does not replace the main server or frontend with the older game-feature branch.

## Verification gate
- [ ] Complete Python test suite passes on this integrated branch.
- [ ] JavaScript syntax check passes.
- [ ] Confirm SQLite schema initialization and chess API integration tests.
- [ ] Confirm D&D solo creation and story progression tests.
- [ ] Confirm Bunker Online API tests with MongoDB.
- [ ] Build Docker image.
- [ ] Deploy a test version and verify health, games, and current platform workflows.

Do not deploy this branch to the production Render service until all checks above pass. The current production service remains unchanged.
