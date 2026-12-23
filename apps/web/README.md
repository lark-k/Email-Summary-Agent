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

## Labeling assignments

An administrator can add an **Annotator** under **Settings → Users**, then open **Manual labeling → Manage assignments**. Choose **New assignment** and keep the suggested batch name, edit it or choose **Add to existing batch**. Pick one or more annotators and select the conversations. Adding the same conversation to the same person's batch again skips the duplicate. Select a batch in the task list to **Rename batch** without losing progress.

Use the batch and annotator filters to check progress. The picker counts conversations and the task list counts individual assignments. Platform and License reflect the current human label. Unlabeled and disputed results appear separately. A task stays unlabeled until its owner submits it, even if another person already labeled the conversation. Choose **Reassign** to transfer work while keeping the original votes.

Annotators land on **My labeling tasks** at `/annotations`. They see their current assignments and their own choices. **Previous** and **Next** move across pages without submitting anything. The browser remembers the last assignment and filters for each signed-in user. It keeps email content and draft reasons out of local storage. Saving opens the next unfinished task. A completed queue still lets the annotator revisit a submitted label.

Read the cleaned conversation and decide whether the customer needs a License action. **Yes** opens the License subtypes and **No** opens the platform subtypes. Switching between them clears the selected subtype. Add an optional reason, then submit with the button or **Ctrl+Enter**. For long threads, use **Expand** or **Jump to latest**.

New conversations stay **Unlabeled** until a person labels them. **Model suggestions** starts collapsed on unlabeled conversations. Expanding it shows the two model outputs without selecting either answer. A new reply can change the model results while preserving the human decision on that conversation.

Administrators can open **Manual labeling → Review disputes**, compare the authors' labels and reasons side by side, and confirm **Adopt this choice**. The decision clears the dispute and updates the review status for everyone who submitted a label.

## Training and evaluation conversations

Open **Monitor → Training & evaluation** (`/datasets`) to browse the current split. Choose **Platform** or **License**, then select a dataset. Search for a subject or an exact conversation ID, with or without a leading `#`. The category filter updates the counts and percentages. Open a row to see the decision, the reason for inclusion or isolation, and the cleaned conversation. Closing the details returns to the same filters and page.

**Training & evaluation stats** in **Manual labeling** and **Improvement center** opens the same breakdown as **Category stats** on the list. Select a count or percentage for the matching conversations. The second number in each count pair selects only usable text. Percentages divide each dataset by the combined training and evaluation count. Pending confirmations and isolated platform peers appear separately.

The conversation list is read-only. Administrators can open the original conversation. Annotators only see their active assignments once they have submitted all their own passes on a conversation. A platform conversation can also appear as an Unclassified negative in the License dataset.

Administrators can open **Model evaluation** from this list, **Training exports** or **Improvement center**. **Active models** shows each workflow's policy, version and matching historical validation results, even when there is no training export.

For a new model, register its fitted `.npz` with the corresponding training export and check the prefilled training time. Choose the current evaluation set or a previous version. Check the eligible count, exclusions and last batch size before starting. **Run history** reopens each run with its original settings. Unfinished cases can be resumed.

After completion, open **Versions** to compare class scores on the same evaluation set. Select a class or confusion cell to inspect the labels and predictions recorded for those conversations. **Combined results** pairs a platform run with a License run. Use **Download report** for the independent report in JSON. **Create candidate** starts a separate release review. See [model evaluation and release checks](../../Docs/architecture.md#independent-model-evaluation) for activation and rollback.

The model review drawer and **Improvement center → Evaluation and activation** both split release checks into batches. Each check uses the displayed configuration for both classifiers and summary parsing. A real summary service shows a token estimate for the entire run. Simulated summaries have no token charge. Follow the current batch and processed count under recent runs.

## Languages

The console is English by default and switches to Chinese with `EN` / `中文` in the top bar, without a reload; Ant Design and dayjs switch with it. The first visit is always English, whatever the browser language. The choice is kept in `localStorage` and, once signed in, saved to the user's profile, which wins when it loads.

Strings live in `src/locales/en.json` and `src/locales/zh-CN.json`. Add a key to both: a key missing from `zh-CN.json` fails the type check, and `npm run check:locales` also catches extra keys, empty text and placeholders that differ. The API returns error codes only; their messages are under `errors.codes` and, for codes in `details`, `errors.details`.
