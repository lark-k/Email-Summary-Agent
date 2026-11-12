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
npm run format:check   # npm run format to fix
npm run typecheck
npm test
npm run build          # output in dist/
```

## Layout

| Path                    | Contents                                                                                                                                |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `src/api/`              | `client.ts` (fetch wrapper; every failure becomes an `ApiError` with the API's error code), TanStack Query client and the session hooks |
| `src/app/`              | App providers, routes, navigation and the Ant Design theme                                                                              |
| `src/components/`       | Layout (side menu, top bar, user menu, status) and shared page parts                                                                    |
| `src/pages/`            | Pages that are not part of the navigation, such as not-found and the error page                                                         |
| `src/locales/`          | UI strings; no text is written in components                                                                                            |
| `src/styles/global.css` | CSS variables that mirror the theme in `src/app/theme.ts`                                                                               |

Request errors: a first load shows its error on the page; failed actions and failed background refreshes show a notification. A 401 clears the signed-in user.
