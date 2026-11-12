# Email Summary Agent Web

The admin console: React, TypeScript, Vite and Ant Design. See [Docs/architecture.md](../../Docs/architecture.md) for the design.

## Development

Requires Node 22+. Run these commands from `apps/web`:

```bash
npm ci
npm run dev            # http://localhost:5180
```

The dev server proxies `/api` and `/health` to the API at `http://127.0.0.1:8000`, so the session cookie stays on one origin. Start the API first (see [apps/api](../api/README.md)); to use another address, set `API_PROXY_TARGET`. The port is fixed because the API links to the console through `CONSOLE_BASE_URL`.

Checks, the same as CI:

```bash
npm run lint
npm run check:locales  # every locale file has the keys and placeholders of en.json
npm run format:check   # npm run format to fix
npm run typecheck
npm test
npm run build          # output in dist/
```

## Layout

| Path                    | Contents                                                                                                                                          |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/api/`              | `client.ts` (fetch wrapper; every failure becomes an `ApiError` with the API's error code), TanStack Query client and one hooks file per API area |
| `src/app/`              | App providers, routes, the sign-in guard, navigation and the Ant Design theme                                                                     |
| `src/components/`       | Layout (side menu, top bar, user menu, status) and shared page parts                                                                              |
| `src/pages/`            | One folder per page (sign-in, overview), plus not-found and the error page                                                                        |
| `src/locales/`          | UI strings; no text is written in components                                                                                                      |
| `src/styles/global.css` | CSS variables that mirror the theme in `src/app/theme.ts`                                                                                         |

Request errors: a first load shows its error on the page; failed actions and failed background refreshes show a notification. A 401 clears the signed-in user.

## Signing in

Every console page needs a signed-in user; a visitor is sent to `/login?next=<page>` and returns there after signing in. With `AUTH_MODE=dev` the page asks for the email of a user added with `email-digest users add`, with no password. Google sign-in is not available yet.

The overview keeps its filters in the address, for example `/overview?date=2026-11-06&group=2`; without `date` it shows today in the API's business time zone.

## Languages

The console is English by default and switches to Chinese with `EN` / `中文` in the top bar, without a reload; Ant Design and dayjs switch with it. The first visit is always English, whatever the browser language. The choice is kept in `localStorage` and, once signed in, saved to the user's profile, which wins when it loads.

Strings live in `src/locales/en.json` and `src/locales/zh-CN.json`. Add a key to both: a key missing from `zh-CN.json` fails the type check, and `npm run check:locales` also catches extra keys, empty text and placeholders that differ. The API returns error codes only; their messages are under `errors.codes` and, for codes in `details`, `errors.details`.
