# Biblio platform integration — Stage 6

This staging branch is based on the current `main` and combines the newer platform work with the game modules from `feature/games-dnd-settings-redesign`.

## Integrated
- Chess API connected to MongoDB and SQLite, including SQLite room schema and indexes.
- Bunker Online API connected to MongoDB-backed Biblio accounts.
- D&D solo scenario engine, room creation mode, and story progression connected to MongoDB and SQLite.
- Current frontend game section includes D&D solo-mode selection and story progression UI.
- Chess client loader is connected to the current Biblio game page and waits for the module before initialization.
- Game catalog includes Chess and describes Bunker Online as a real multiplayer game.
- Docker image includes the game modules and static assets; runtime dependencies include python-chess and Pillow.
- Frontend asset versions were bumped to avoid stale immutable browser caches.

## Preserved from current main
The current `main` remains the base for the social graph, notifications, book library, reviews, author pages, photographer profiles/feed, account settings, and reading workflows.

## Verification
- [x] Python test suite: 66 tests passed.
- [x] JavaScript syntax: `script.js`, `chess.js`, and `games/bunker-online.js`.
- [x] Docker image build passed.
- [ ] Render staging deployment and live end-to-end checks.
- [ ] Confirm production migration and cutover plan.

## Deployment safety
The Render production service is still configured to deploy `feature/games-dnd-settings-redesign`; it was not changed during this integration. The feature branch and `main` have diverged, so this PR must not be merged or deployed to production as a blind branch switch. First provision a staging service with the required Biblio database configuration, verify all game and platform flows, then plan the production cutover deliberately.
