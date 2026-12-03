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
- Render health-probe support: `HEAD /` now returns HTTP 200 without a response body.

## Preserved from current main
The current `main` remains the base for the social graph, notifications, book library, reviews, author pages, photographer profiles/feed, account settings, and reading workflows.

## Verification
- [x] Python test suite: 69 tests passed, including MongoDB-backed chess room create/join/move, avatar serialization, access control, and D&D solo story persistence.
- [x] JavaScript syntax: `script.js`, `chess.js`, and `games/bunker-online.js`.
- [x] Docker image build passed.
- [x] Render staging deployment is live at https://biblio-staging.onrender.com.
- [x] Separate MongoDB Atlas staging database connected; seeded game catalog contains D&D, Bunker Online, and Chess.
- [x] Render health probes: `HEAD /` and `GET /` return HTTP 200.
- [ ] Browser-level end-to-end tests with real staging accounts, including multiplayer Chess and Bunker Online.
- [ ] Configure staging email delivery if verification flow needs to be tested.
- [ ] Confirm production migration and cutover plan.

## Deployment safety
The Render production service is still configured to deploy `feature/games-dnd-settings-redesign`; it was not changed during this integration. The feature branch and `main` have diverged, so this PR must not be merged or deployed to production as a blind branch switch. The separate staging service uses its own MongoDB database. Complete browser-level tests and prepare a deliberate production cutover plan before changing the production branch or merging this integration.
