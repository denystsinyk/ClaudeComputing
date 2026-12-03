# Local frontend

This React and Monaco UI supports prebuilt and private generated problems, OpenAI/Gemini/Groq/Nemotron/OpenRouter key connection, structured generation choices, workspace loading and saving, visible-test runs, hidden-test submissions, job polling, and submission history.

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

Open **Generate a problem**, select OpenAI, Gemini, Groq, Nemotron, or OpenRouter, connect your own key for that provider, choose a topic/style/difficulty/duration and optional notes, then generate. Keys are stored separately only in the local API process memory and are not returned by the API. Generation may use an initial provider call and one repair call. Keep the page open to watch the latest job; the generated problem remains in your private library if you leave. Use **Refresh problems** after returning. Docker must be running for package validation; live generation requires a valid key with access to the configured model. Gemini's free tier is subject to project/model limits and Google's free-tier data-use terms; it does not require a billing change in this app. Groq's free tier is subject to GroqCloud's rate limits (requests/day and tokens/minute); larger problems may exceed the free output budget on first try or repair. Nemotron's free trial tier is intended for evaluation and prototyping with limited rate capacity; it does not require a billing change in this app. OpenRouter's free tier routes to available free models; quality can vary more than with a fixed model.

Run `npm run build` and `npm test` for frontend checks. The UI uses visible problem data only; submit results show verdicts and counts without hidden-test details.

Enable **Vim mode** above the editor for Vim keybindings, powered by `monaco-vim`.
This includes `hjkl` motions, word motions, operators such as `dw` and `dd`,
visual mode (`v`), undo (`u`), and search (`/`). Press `i` to insert and `Esc`
to return to normal mode. The status bar shows the current mode and command input.
The toggle applies across file tabs and resets to off when the page reloads.
Use the workspace **Save** button to persist edits to the API.
