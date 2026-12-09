# Local frontend

This React and Monaco UI supports a team-authored problem catalog, workspace loading and saving, visible-test runs, hidden-test submissions, job polling, and submission history.

From the repository root, start the API in one terminal (Docker is required for run and submit):

```sh
make api-local
```

In another terminal:

```sh
cd frontend
npm install
npm run dev
```

Open the URL printed by Vite and paste the local bearer token printed by `make api-local`. The token stays in page memory and is cleared on reload. The Vite dev server proxies `/api` to `http://127.0.0.1:8080`; set `VITE_API_BASE_URL` for another same-origin API base URL. Monaco and its editor worker are bundled locally. The token is sent as an Authorization header, never as a user ID.

After signing in or connecting to the local API, choose an exercise from the
**Problems** page, sorted from easy to hard. Use **Back to problems** to return
from the editor and **Refresh problems** to pick up new catalog entries.

Use the **My tests** tab to write a pytest draft for the selected problem.
**Run Tests** runs it alongside the provided tests. Drafts stay in the page
until reload and are excluded from **Submit**.

Run `npm run build` and `npm test` for frontend checks. The UI uses visible problem data only; submit results show verdicts and counts without hidden-test details.

Enable **Vim mode** above the editor for Vim keybindings, powered by `monaco-vim`.
This includes `hjkl` motions, word motions, operators such as `dw` and `dd`,
visual mode (`v`), undo (`u`), and search (`/`). Press `i` to insert and `Esc`
to return to normal mode. The status bar shows the current mode and command input.
The toggle applies across file tabs and resets to off when the page reloads.
Workspace edits autosave to the API after a short pause. Use **Save** to save
immediately or retry a failed save. If another session saved a newer revision,
**Reload workspace** discards local edits and loads the server copy.
On desktop viewports, drag the vertical or horizontal dividers (or use arrow
keys on them, and double-click to reset) to resize the problem, editor, and
results panes independently.

## Deployed sign-in

The deployment workflow sets `VITE_COGNITO_REGION`, `VITE_COGNITO_CLIENT_ID`,
and `VITE_API_BASE_URL` when building the site. Invited users sign in with
their email and temporary password, then set a permanent password. The app
keeps Cognito tokens in page memory and refreshes the access token during the
session. Reloading the page requires signing in again.
