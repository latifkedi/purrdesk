# Değişiklik günlüğü

## 0.8.12 — 2026-12-31 (preview)

Includes 0.8.10 and 0.8.11.

- Codex: with several Codex terminals in one folder, `/new` in one of them moves that chat view to the new conversation.
- Pressing Resume right after an agent exits no longer sometimes says the session does not exist.
- Agents can open a search or filter address directly (`?q=…`, page numbers, `#/…` pages of web apps) instead of typing into the page's search box. If an address carries a sign-in code, key or session, that part is still dropped.

## 0.8.11 — 2026-12-31 (preview)

A second round on the chat view and the agent's browser. Includes 0.8.10.

- Codex: with two Codex terminals in the same folder, each chat view shows its own conversation; both used to stay empty. A Codex started by hand in a shell terminal is recognised too.
- Codex: a conversation that has been quiet for 30 minutes stays in the chat view, and a step that takes longer than 10 minutes no longer looks finished.
- Codex: after `/quit`, the chat view knows the session is over, so a prompt is no longer typed into the shell.
- Agents fill forms correctly while you work in another window. Fields that open a list on focus or are checked when you leave them now notice the agent.
- A verification code split into single-letter boxes is spread over them, and old sites that filter a list on every key press react to what the agent types.
- The "security code" sent to your phone is no longer taken for a card code, and links such as "purchase history" are no longer taken for a purchase, so you are asked less.
- A password's destination is checked more strictly: a submit button with its own address counts, and neighbours on shared hosting (`name.github.io`) are different sites.

## 0.8.10 — 2026-12-31 (preview)

The chat view works on every computer, and agents use the browser faster.

- The chat view opens with your running conversation, and you can write in it, without a Claude Code hook. Before, on a computer set up with the installer, it stayed empty and nothing could be typed. Purrdesk now reads the session files Claude Code keeps itself: state, permission questions, queued prompts, Stop, /clear and resuming all work.
- The conversation in the chat view comes straight from the agent's own file, not from the chat archive: it also shows while the archive is off or still indexing, and new messages appear sooner. Nothing extra is stored.
- You can write to Claude as soon as it is open, before its session is known. If it is asking something first (trust this folder?), the question shows in the chat view and your prompt waits.
- With no agent in the terminal, the chat view says so and has a button that opens Claude there.
- After you stop a turn before any answer, the next prompt no longer sticks to the stopped one.
- Claude Code's current folder-trust question (without numbers) can be answered from the chat view; it used to stay invisible there.
- When the agent has a window open in the terminal (`/model`, settings, a question), the chat view says so, and a prompt you write is kept instead of being typed into that window.
- What Claude Code answers by itself shows in the chat view too: `/context`, an unknown command, and `!` shell commands with their output. Long pasted text no longer shows its wrapper tags.
- After `/rewind` (or Esc twice), the chat view no longer shows the messages you took back.
- "Seal and close" also finishes on a computer without the hook; it used to wait until its time ran out. Terminal titles follow the conversation there too.
- Without the hook, Purrdesk also knows now when a turn ended at a usage limit or another API error. Continuing on the next account, resuming after the limit resets and the prompt queue work there as they do with the hook.
- An agent that crashes a few seconds after opening no longer stays "working" forever.
- A Claude terminal that has just opened says the agent is starting; it no longer claims there is no agent for a few seconds.
- Agents type passwords without asking you each time. Purrdesk checks where the password goes instead: it is never typed on a page without https, and you are asked only when the form sends it to another site or the same password was just used on a different one. Passwords stay out of page summaries, logs, the chat view and the chat archive. Paying, permanent deletion and card details are still asked about.
- Filling from the password safe asks once per site; until Purrdesk closes, that site is filled without a question.
- Agents use the browser faster. Steps in a row no longer wait for the page to go still after each one, and pages that keep moving (a clock, an animation) no longer cost over a second per step. After a click, Purrdesk waits for the data the click asked for, so the agent reads the finished page the first time.
- After an action, agents get only what changed on the page, and element numbers stay the same while the page is open, so they don't have to read the whole page again. A button that is about to appear or become active is tried again for a moment instead of failing.
- Agents can read what is selected in a site's own dropdown lists.

## 0.8.8 — 2026-12-31 (preview)

- Browser panes come back when Purrdesk is opened again, at their old place and size, with their tabs. A page loads only when its pane is on screen. When you restore the last layout, the pane goes back between its terminals. Incognito, excluded and sign-in pages are not kept; addresses are kept without what follows the "?", as in history.
- Before sending a form that has a credit card field, an agent asks you whatever language the button is in ("Weiter", "Suivant"). Forms without a card field are not asked about.
- The Projects page says "click a card" now, a failed "Add pane" says so, and two hints name the settings tab by its real name.

## 0.8.7 — 2026-12-31 (preview)

The new look reaches every page, and moved panes behave.

- Projects are cards with a letter mark; the corner of a card glows amber when an agent there waits for you and green while one works. Routines show the time of the next run large, like a departure board. Agents on Chiefs are equal tiles.
- The chosen row in Chat History and the command palette, and the open tab in Settings and on a project page, are now the exact opposite of their background, like the side menu. In Chat History the agent's words stand free and tool steps are quieter.
- Home: the number no longer touches the usage ring, names are not cut in narrow cards, and lists end at a whole row with an arrow when there is more.
- After a restart, a tab that held a browser pane next to terminals keeps the places and sizes of its terminals. Before, one pane that did not come back reset the whole tab to equal strips.
- Moving a pane no longer redraws it: its scroll position stays, and with the arrow keys you can keep moving the same pane.
- Clicking a pane's title no longer takes the keyboard away from the terminal; before, what you typed next was lost and an arrow key moved the pane. With the Tab key you can now reach the title buttons of another pane.
- If a pane closes while you are dragging, nothing breaks and no preview is left on the screen.
- After Back or Forward, closing or switching panes with the keyboard acts on the pane you see selected.
- A state of an agent that this version doesn't know shows as "Unknown" instead of breaking Home or notifications.

## 0.8.6 — 2026-12-31 (preview)

Bugs found by hand in 0.8.5 are fixed, and Purrdesk gets a new look in strong black and white.

- A second browser tab opens again. With one tab open, Purrdesk could no longer find its own main window, so new tabs and other window actions failed with "no main window".
- The page summary agents read names every button: text in the button's value, the picture or icon inside it, or a label elsewhere on the page. Before, such buttons came out empty on some sign-in pages.
- In a split tab, the browser's "+" and the pane's "×" no longer sit on top of each other.
- Home fits on one screen, also at 1280 x 720. Agents, Projects and Open tasks are cards of the same size, side by side; long lists scroll inside their card. The launch strip at the bottom is gone, "Start agent" is a button at the top.
- One "Add pane" button replaces the two split buttons and finds the best place itself. Panes are small windows with a name, maximize and close buttons: drag the title to dock a pane at any side or swap two panes, or move it with the arrow keys. Sizes are kept per tab.
- What is selected is now the exact opposite of its background: white on black, black on white in the light theme. Your own messages in the chat view and in Chat History stand out the same way, on the right; tool output is no longer labelled as yours.
- A beam of light opens at the top of Home in the color of what is going on: amber when an agent waits for you, green while agents work, white when it is quiet. Other pages have a fainter one.
- "Daemon connected" is no longer shown; a lost connection still is.
- Agents can act on pages on this computer (localhost), unless you excluded them. Purrdesk's own service stays closed.
- Before paying, deleting or typing a secret, agents now also ask at icon-only buttons, at a plain "Yes" or "OK" in a dialog about paying or deleting, and in eleven more languages. It is still recognition by text and icon, so it can miss a step.
- An agent's question goes away when its tab is closed or moves to another site; before, the agent's next steps waited up to a minute for it.
- Agents read and use the parts of a page that sit in a frame of the same site or in a web component, common on school and office sites. Frames from another site still can't be read, and the agent is told so.
- Agents can point at a control to open menus that only appear under the mouse.
- A message or question box (alert, confirm) that appears when an agent clicks no longer freezes the page and the agent: ordinary questions are accepted, ones about paying or deleting are asked to you first, and the agent reads what the box said.
- On older pages, form fields get their name from the table cell or text next to them, and things that act like a button without being one (a clickable cell or card) are listed too. Lists show their label, not their internal name.
- Agents see and use styled checkboxes whose real box is hidden behind its label, and dates, times and numbers are written the way the field expects ("5.1.2027" becomes 2027-01-05). A value the field refuses is now an error instead of a silent "typed".
- A web page follows its pane when two panes of the same size change places.

## 0.8.5 — 2026-12-30 (preview)

Agents work on web pages for you, faster, and ask only when it matters.

- Several steps in one call: an agent can fill a form, press keys, scroll and wait for a text in a single request, and gets the new page summary back with it. A form with four boxes takes 2 calls instead of 7. If the page changes or a step fails, the remaining steps are not carried out and the reason is given. Stop works between every two steps.
- No fixed waits: typing no longer waits 180 ms, and a click waits only until the page is still. A page is read as soon as its content is there, not after every image has loaded.
- New abilities: pressing keys (Enter, Tab, Escape, arrows, Page Down and others), waiting until a text appears, and scrolling pages whose content sits in an inner box. A control covered by something else is no longer clicked blindly.
- With the agent permission on, agents act without asking, except at three steps: paying or ordering, deleting, and typing a password or card. One press answers; no answer within a minute counts as No. These steps are recognized from the text of the button or field in Turkish and English, so an icon-only button or another language can be missed.
- Stop now closes everything: text of a page shared with agents and the tab list can't be read either until you press Continue, also after Purrdesk is restarted.
- Pages on this computer (localhost, 127.0.0.1, [::1]) open inside Purrdesk, in a separate browser environment that ordinary sites don't share. Purrdesk's own service stays closed to them, and agents still can't act on local pages.
- YouTube videos open again from history: the video's id is kept, everything else after the "?" is still dropped.
- If a page contains a local file path, only that line is hidden from agents instead of the whole page. Pages that mention protected folders are still refused.
- An agent going to an address without naming a tab stays in its own tab and never replaces an excluded site you have open.
- Reloading the window no longer offers the tabs that are already open as "last session"; two saved YouTube videos are suggested separately.

## 0.8.4 — 2026-12-30 (preview)

The in-app browser, reworked: a new look, search from the address bar, and many small annoyances gone.

- The address box also searches: words go to the search engine you pick in Settings (Google, DuckDuckGo or Bing), and open tabs and visited pages are suggested as you type. Local paths, addresses with a password in them and unsupported schemes are never sent to a search engine.
- New look: site icons, a loading line, tabs that sit on the toolbar, the site name standing out in the address, and a layout that adapts to narrow panes. A new "⋯" menu holds zoom, mute, copy address, type address into the terminal next to it, reopen closed tab, reopen last session and open in external browser.
- Menus and dialogs no longer make the page disappear: a still picture of the page stays in place. No picture is taken of a page where a password field was seen, and agents never get it.
- An empty tab shows recent sites, closed tabs and last session's tabs. Settings can make it the default for new tabs. Private tabs, excluded sites and sign-in pages are never listed, and "Clear all" in history removes these traces too.
- Keyboard: Ctrl+W on the toolbar closes only the current tab instead of the whole pane; Ctrl+T, Ctrl+L, Ctrl+H, F5, Alt+arrows, Ctrl+Tab and zoom keys work both in the page and on the toolbar. Typing after Ctrl+L or Ctrl+T goes to the address box, and the keyboard returns to the page after you go to an address, close a dialog or come back to Purrdesk.
- A link clicked in a terminal opens as a tab in the browser pane that is already there instead of splitting again. Ctrl+click in a page opens the link in the background, next to its opener.
- Local links such as http://localhost:5173 are still not opened inside the app, but now the reason is shown and the address is copied instead of nothing happening.
- "Blocked" notices go away when you move to another page, blocked frames inside a page no longer raise one, and a blocked pop-up can be opened in a tab.
- Bookmarks: the star in the address box (Ctrl+D) keeps a page on this computer. Bookmarks appear on the start page and first among suggestions; agents don't get them.
- Each site keeps its own zoom level. Private tabs and excluded sites are not remembered, and "Clear all" in history resets the levels.
- Right-clicking a tab offers reload, duplicate, mute, bookmark, copy address, close, close others and close to the right.
- Agents in the browser: a page summary used to carry only the first 120 characters of the page text; it now carries the text itself (scroll for more), the options of lists, checked boxes and the scroll position. Going to a page or clicking a link waits until the page has loaded and says what changed, including a new tab.
- Agents can press Enter after typing (searches could not be sent before), choose from lists and go back. They no longer click disabled controls, and wait when you are typing in the same page.
- An agent that opens or changes a page no longer takes you away from the terminal you are typing in. Without a tab id it clicks in the tab it was working on, and reads the page you are looking at instead of the first tab. Requests that arrive together are all carried out, one after another.
- You can follow the agent: a line above the page shows its last step and the tab is marked, also between steps. When its page is not on your screen, the top bar shows it, with a stop button. Stop now holds until you press Continue; before, it cut only the current step and the next request went through.
- Tabs show when a page plays sound and can be muted; they can be dragged into a new order and closed with a middle click. History is grouped by day, and the command palette finds every open web tab, not only the one in front.

## 0.8.3 — 2026-12-28 (preview)

Chat view: results land on the right step, Codex output reads properly, and very long sessions stay light.

- When an agent runs several tools at once, each result (and its error mark) is matched to its own call, even if results arrive in a different order or after another message. Conversations archived earlier keep matching by order.
- Codex commands: the technical header of the output is hidden and a failed command is marked as failed instead of done.
- A chat left open for hours drops its oldest messages from the page while you are at the end; "Older messages" brings them back.
- Focus returns to the prompt box after "Compact context" and after closing the search.

## 0.8.2 — 2026-12-28 (preview)

Makes answering permission questions in the chat view safer, and keeps the last lines readable.

- Permission buttons: a double click or a slow agent can no longer pass an answer on to the next question. The card stays locked until the answered question leaves the terminal screen, and the screen must stand still before the answer is sent.
- When the terminal does not show the whole request, the card says so and offers the terminal instead of approve buttons, so you never approve something you cannot see. Lines split by a narrow terminal are read as one.
- The file diff in the card is shown only when its lines match what the terminal asks about, so a previous change to the same file is never shown in its place.
- When a permission card opens, the conversation moves up and its last lines stay above the card; a long diff in the card scrolls on its own.
- New answers open paragraph by paragraph instead of appearing at once.

## 0.8.1 — 2026-12-28 (preview)

The chat view of agent terminals (still experimental) reads like a real conversation and can answer permission questions.

- Answers show up about a second after the agent writes them: only the open session is read, not every transcript. Your prompt appears in the conversation as soon as it is sent.
- Permission requests can be answered in the chat view. The question and its options are read from the terminal word for word; the answer is sent only after the terminal shows that option selected, and never if the question changed. When the question cannot be read, you are sent to the terminal as before.
- Tool steps say what was done in one line (files changed, commands, files read), failed and refused steps are marked, and every changed file shows its diff.
- Tables, nested lists, task boxes, links, italics, dividers and unfinished code blocks are formatted. Code marks comments, strings and keywords without color; long code, output and pasted prompts are folded, and output can be copied. Chat history and routine results use the same formatting.
- The list stays where you are while new messages arrive, says how many there are, and keeps its place when you go to the terminal and back.
- Working time, the current step and Stop sit above the prompt box. Page Up and Page Down scroll the conversation from there.
- Questions the agent asks with its own question tool are answered the same way, and a plan sent for approval is shown as readable text.
- Search (Ctrl+F) keeps the whole conversation in view: matches are marked in place, Enter and Shift+Enter step through them.
- The chat view fits narrow panes, and an empty session says what to do instead of "Loading".

## 0.8.0 — 2026-12-28 (preview)

A new look for the whole app: same black and white, with real depth, softer light and livelier motion.

- Cards, buttons, dialogs and lists now stand apart from the page with their own surface, a thin top light and soft shadows, in both dark and light theme.
- Agent states show as tinted pills, a working agent gets a moving light around its mark, and the usage ring has a measuring scale.
- Projects list shows the next step under each name, and the project terminal has a single quiet launch row under its tabs.
- Empty, missing and error screens are centered with an icon and a clear next step.
- The home screen opens with a soft light in the color of what matters now (amber when an agent waits, green while one works), counters roll to their value and the usage ring fills up with its scale.
- Working, waiting, failed and finished agents are told apart at a glance by color, a corner icon and moving bars while they work.
- The command palette is deeper and easier to scan, with icon tiles and a key hint row. Chat history is split into two cards.
- Project rows are taller and show phase, next step and agent state; the project page has a sliding tab line and its side column fades out instead of being cut.
- Buttons, rows, icons and segmented switches react to hover and press; all of it stays still when reduced motion is on.
- Routines, Chiefs and the task board use the same cards and tinted pills; the next run of a routine is easy to spot.
- The terminal page is calm: nothing moves by itself there, its tools sit in one quiet group and the status bar shows the agent state as a pill. The new terminal menu no longer opens under the connection note.
- The side panel is shorter and says each thing once: open tasks are counted next to Chiefs, waiting agents next to Terminals, limits stay in the top bar. Agents show what they wait for, projects have a letter mark, and long names fade out instead of being cut.
- Paths, branches, code and shortcuts use Geist Mono, which ships with the app (OFL-1.1, about 70 KB). The terminal text is one size larger with more line space, and the smallest labels grew by one step.
- The welcome and setup wizards mark the chosen answer clearly, and each new question slides in.
- The home screen opens faster when "See all" is on: it shows up to 20 projects and links to the Projects page for the rest.
- Terminal tabs that do not fit fade at the edge instead of sliding under the tools. The side panel lists recent projects that have no agent running, so names are not repeated.
- Confirmation dialogs carry an icon, and the button that deletes is really red. Chat history no longer shows an empty scrollbar, and the diagnostics filters no longer overlap.

## 0.7.9 — 2026-12-27 (preview)

Fixes a data loss in the chat archive when a hidden terminal is open, and keeps text you were typing in more places.

- Quit from the tray asks first when queued prompts, or sessions waiting for a limit to reset, would be lost. Terminals keep running in the background as before.
- History: a very long session shows its latest 2,000 turns instead of its first, and says how many earlier turns are hidden.
- Agents' Purrdesk MCP tools find the local service when `paths.data_dir` is set to another folder.
- Accounts: deleting an account also deletes its automatic switching limit. Before, an account added later could silently start with the deleted one's limit.
- Data import: times written in UTC (YouTube history) count toward your own day instead of the UTC day.
- Installing an update from Settings asks first when open terminals, running routines or queued prompts would be stopped. "Quit and close terminals" in Settings lists them too.
- Setup wizard: the background service no longer restarts itself while a routine is running.
- Changing the language also asks first when a session is waiting for a limit to reset.
- Chat archive and history: opening a hidden terminal no longer deletes the conversations of a normal terminal in the same folder. Conversations whose terminal isn't known are still left out.
- Accounts: when a running terminal switches at the usage threshold, a prompt you were typing in the chat view, and the chat view itself, move to the new terminal instead of being lost.
- Accounts: a terminal you renamed keeps its name when its work continues on another account.
- Limits: a "Resume at reset" you cancelled no longer comes back by itself after the next usage measurement.
- Limits: after a session continued on another account and you closed that terminal, the old terminal no longer resumes the same work when its limit resets.
- Changes window: a review note you have not added yet is kept when you close and reopen the window, and a note added while the others are being sent is no longer deleted.
- Notifications: a permission request or finished turn within a minute of the previous notification is announced when the minute is up, if it is still waiting. Before, it was never announced.
- Notifications: clicking the notification of a closed terminal opens its project instead of another terminal.
- Terminals: a tab that also shows a private browser page no longer splits in two after the connection comes back.
- Changes window: a commit message you are typing is kept when you switch to "Branch commits" or close and reopen the window.
- A commit, merge, new worktree, note write, launch or template that fails after you closed its window or menu now says why in the top bar. Before, nothing was shown.
- Project page: a "next step" you kept editing while the previous one was being saved is no longer deleted, and a launch or pin error from one project no longer shows under the next.
- Project page: handoff notes from an English setup show their fields, and the next step can be edited.
- Vault: a next step with a hidden line break (pasted from Word or the web) no longer loses its rest when edited, and board tasks containing one are listed.
- Task board: after you change a task's status, the box no longer shows a different status as selected.
- Setup: a repository with " - " in its folder name gets a project card that is actually listed ("Work - 1" becomes "Work-1").
- Worktrees: when another program holds the folder during removal, Purrdesk says the worktree was deleted, removes its branch and names the leftover folder. Before, it said it could not be removed.
- Routines: a routine you turn off while its edit form is open is no longer turned back on when you save.
- Routines: a routine interrupted by a shutdown runs again even if the database was busy at the next start.
- Routines: run history shows the error instead of "No run history yet" when it could not be read.

## 0.7.8 — 2026-12-27 (preview)

Fixes for routines, the chat archive and text you have not saved yet.

- Routines: a scheduled agent is no longer turned off because its account's usage limit was full; it carries on after the limit resets.
- Routines: if a run's result could not be written for a moment, it is saved on the next try. Before, the output was lost and the routine did not run again until Purrdesk restarted.
- Routines: they no longer wait for a far-off time after the computer's clock was wrong and got corrected.
- Unsaved text in the routine form, and a next step you are typing on a project page, is kept when you switch pages.
- Chat archive: a conversation is no longer deleted when the agent's own session file is emptied or corrupted, and a full conversation is not replaced with a shorter copy from another account.
- Chat export reports an error instead of saving an incomplete file when the archive can't be read.
- Restore: tabs from an unanswered restore offer are offered once more after the next restart instead of disappearing.
- Changing the language asks first when queued prompts would be lost.
- A half-written launch template is kept when you close and reopen the templates window.
- Intro: "Start over" shows an error and can be retried when the old answers could not be cleared, instead of opening with them.
- Agents are told when the text of a long web page was cut.

## 0.7.7 — 2026-12-27 (preview)

Run your project's checks before merging a worktree, and automatic account switching keeps working in long sessions.

- Changes window: you can save a command per project (tests, lint, build) and run it in the worktree before merging. The result and the end of the output stay visible, a failure can be sent to the agent, and the merge confirmation says so. It only runs when you press the button.
- Accounts: automatic switching can return to an account once its limit has reset. Before, a long session with two accounts could switch only once.
- Limits: "Resume at reset" waits for the window that is actually full; with the 5-hour limit at 100% it no longer waits days for the weekly reset.
- Accounts: when a running terminal switches at the usage threshold, its queued prompts continue on the new account, and a terminal where new work has started is no longer closed.
- Built-in browser: changing the language no longer closes your open browser tabs (private tabs still close).
- Agents: a permission request no longer disappears when another tool running in parallel finishes or its start event arrives late. A session opened with a first message no longer shows "your turn" while it is working, and its first finished turn is announced.
- Requests rejected as invalid (for example a quick note that is too long) show the reason at once instead of "No answer" after 10 seconds.
- Project page: history no longer keeps the previous project's sessions when you switch projects, and the page refreshes on its own after the connection comes back.
- New menu: if a sign-in terminal can't open, the reason is shown; double-clicking no longer opens two.
- Agents' Purrdesk MCP tools work on computers with a system proxy; the bridge connects to the local service directly.
- Data import: searching or filtering the source list after choosing a file no longer saves that file under a different source.
- Setup wizard: changing the vault folder drops the previous folder's check result and its "already in vault" projects, and a wizard closed while saving does not reopen with the old draft.
- Password safe: the offer to securely delete the imported export file stays after the safe locks or you leave the tab.
- Vault edits: a late answer for an earlier edit no longer shows up in the next one.
- Search (Ctrl+K) says when history is still being indexed or the search failed, instead of "No matching results". In project history, "More" can be pressed again if a page could not be read.
- A window maximized on another monitor opens there next time.

## 0.7.6 — 2026-12-27 (preview)

Mostly fixes: files, notes and records that could be lost when another program held a file for a moment are now kept, and the built-in browser recovers after a crash.

- Routines: each agent routine can have its own account. Without one, it keeps using the default account (or the next free one when automatic switching is on).
- Limits: after you sign in to another account in the same folder, the previous account's percentages are no longer shown as the new one's.
- Chat view: a prompt is no longer added silently to text you typed in the terminal and did not send; you are told first, and a second Enter sends it. Text typed right after Enter no longer sends the previous prompt again.
- Sessions: when you answer a question an agent asked in the middle of a turn, the session shows as working again and you are told when it finishes. A session without hooks follows its process instead of staying at its first state.
- Restore: "Restore the last layout" keeps the pane sizes you set. A Claude terminal restored without its old conversation takes the title of the new one.
- Terminals: coming back to the Terminals page no longer squeezes background terminals to 80 columns. A reply the terminal sends by itself no longer counts as unsent text, which could hold the prompt queue, "Resume at reset" and automatic switching.
- Built-in browser: Reload on a crashed tab loads the page again, and a page that only hangs for a moment is no longer treated as crashed. Deleted history no longer comes back when you close a tab that was open at the time. When the exclusion list could not be read, adding a domain no longer replaces the saved list.
- Built-in browser, for agents: open and shared tabs are visible to agents again after the background service restarts, and an agent that does not name a tab navigates the active one instead of the first one.
- Passwords: when the vault file is held by another program, an older backup is no longer written over it. Turning the clock back no longer locks the vault for a long time. Importing a duplicate entry keeps its note, one-time code and address. On shared hosting, different customers' sites are no longer treated as the same site. A copied password can no longer stay on the clipboard without being cleared when marking it as private fails.
- Notes: a note saved in another editor while Purrdesk waits for the file is not overwritten, and a "next step" longer than the screen shows is not cut when you save it.
- Task board: names under private folders and tasks of a card that could not be read are no longer shown.
- Data import: importing the same data again keeps a note you edited, and a record file that could not be read is not treated as empty.
- Setup: answers you gave in the introduction are kept when the draft can't be read at that moment, a profile that is not UTF-8 no longer stops the setup, and an installer that leaves a process in the background no longer hangs. A setup that changes the code folder clears the old project list.
- Tool connections: a lock left by a crash no longer blocks connecting MCP forever, your comments in `config.toml` are kept, and a setting an agent wrote meanwhile is not overwritten.
- History and usage: archived Codex sessions and transcripts over 128 MB are counted, an interruption no longer counts as a turn, and an OpenCode session that was locked during a scan is picked up later. A chat cleaned up by the size limit does not come back as a short copy. A damaged API usage file is kept aside instead of being reset.
- Updates and moving: one locked file no longer stops the rest from being rolled back, and a moved copy keeps databases, nested repositories and branches whose names start with `build/`. A failed database backup no longer pushes out a good one.
- Uninstall: if the settings file can't be read, a vault inside the data folder is not deleted, even with the option that removes data.
- Diagnostics and logs: secrets with a prefix (such as `DB_PASSWORD`) and Windows paths with doubled backslashes are masked.
- Settings: a global shortcut that could not be saved goes back to the previous one. Long jobs no longer say "No answer" after 10 seconds. An unfinished quick note is kept.

## 0.7.5 — 2026-12-24 (preview)

Routines can really run Claude for you and tell you when it is done, and limit warnings no longer react to text on the screen or to another account's numbers.

- Automatic account switching no longer cuts a running turn because a limit message appeared on the screen (for example in a file the agent was reading). It waits for the turn to end and switches when the turn failed on the limit, or when the account's usage is really full.
- The prompt queue is no longer put on hold by such a message either, and the "limit reached" warning is not shown when the turn did not fail and the account's fresh measurement is not full.
- Limits: with several Claude accounts, the shared vault file (`.runtime/limit.json`) no longer shows another account's usage as the main account's. The weekly reset time tells them apart; when it can't, the Limits page says so. A window whose reset time has passed is not shown with its old percentage.
- New worktree: "Copy .env files" brings the git-ignored `.env` files, and files matching the repository's `.worktreeinclude`, into the new folder. An unchanged copy does not block deleting the worktree.
- Routines that start an agent now work: the default choices (PowerShell, Claude Code) ignored the prompt, so the run did nothing or failed. Only the Claude profiles that take a prompt are offered, including a new one that edits files without asking (choose it yourself; it can also move or delete files in the chosen folder, but other commands still need permission); Claude runs without a window with your default account (or the next free one when automatic switching is on) and its answer is in the history, formatted, with a copy button. Routines saved with the plain Claude profile are fixed too. The folder can be picked with Browse.
- Routines: when a scheduled routine fails, runs out of time or is turned off after repeated failures, you get a notification. A scheduled agent routine also tells you when it finishes, once; its session no longer adds a "your turn" notification of its own. Before, you only saw it on the Routines page. A one-time routine that gets a new time while it is running keeps that time.
- Routines: a running routine has a Stop button. Before, only turning the routine off or the emergency stop ended a run. The list no longer reorders itself each time a routine runs, and a run you stopped is not shown as an error. The page says that routines keep running after "Quit" in the tray, and "Quit and close terminals" asks first when one is running.
- Routines: a finished Claude run can be resumed in a terminal from its answer, with the same account.
- Routines: when a run is stopped or runs out of time, its Claude session no longer stays "Working" on the home page.
- Search (Ctrl+K): a prompt that is in both the history and the chat archive is listed once.
- Chat history: a shorter retention time or a smaller size limit asks before it is applied, because older chats are then deleted from the archive for good.
- Launch templates can be edited, and a built-in one can be copied as a starting point. A new template starts with a profile that takes a first message.
- Settings, own API keys: the text now says that no feature uses the key yet, so the budget stays at zero.
- In English, launch profiles have English names in the template editor and Settings.
- Settings: the automatic account switch is saved as soon as you flip it, like the other switches. Before, it was lost unless you also pressed Save.
- Shortcut hints on the home and project pages follow the keys you set in Settings. Ctrl+1 to Ctrl+9 open the projects in the order shown in the sidebar, pinned ones included.
- Worktrees: removing or merging a worktree no longer overlooks new, uncommitted files when Git is configured to hide untracked files; removing one could delete them. Removing a worktree with a very large folder (such as `node_modules`) is no longer cut off halfway, and the app waits for the result instead of saying "No response".
- Changes window: the first commit in a brand-new repository works, and its staged files show their diff.
- Project page: a next step you were editing no longer carries over to another project's card when you switch projects.
- Accounts: automatic switching uses the same usage figures the app shows, so a full account is no longer picked for a new terminal. Changing the switch no longer deletes your own comments in `masa.local.toml`.
- Restore: the same Claude conversation is no longer opened twice when one of the tabs was a "continue" tab.
- Prompt queue: Shift+Tab, Ctrl+O and Ctrl+T no longer count as unsent text, so the queue, "Resume at reset" and automatic switching keep working. A prompt queued for a terminal that is not on screen is sent when the turn ends. Pressing Resume while the session is still starting no longer leaves the queue stuck.
- Terminals: the Split buttons and shortcut also work while a browser pane has the focus. If searching the terminal log fails, the search bar says so instead of "No matches".
- Chat history: a deleted chat no longer comes back as a Purrdesk copy on the next scan, a chat whose source file came back can be resumed again, and search also finds chats by title. Deleting a Codex chat that Codex had moved to its own archive also removes Purrdesk's older copy of it, and "Load more" no longer repeats a chat.
- Routines: a routine whose folder, command or profile no longer exists can be turned off. Turning on a one-time routine whose time has passed asks for a new time instead of running it right away. A very long agent answer that had to be cut now starts with "[…]".
- Home: a task whose project is written as a vault link opens that project, and a waiting session opened outside Purrdesk no longer shows a "Go to terminal" button that does nothing. The shortcut for the next waiting session skips sessions it cannot open.
- Updates: switching the channel drops the previous channel's result, and the install button says so when there is nothing left to install.
- Built-in browser: closing two shared tabs quickly no longer brings the first one back, and the address bar accepts typing when the active tab changes under it.
- Data import: changing the file or source drops the running preview and the chosen sender, chat and vault approval, so you never save a file you did not preview.

## 0.7.4 — 2026-12-24 (preview)

A session stopped by the account limit can carry on by itself at the reset time, and conflicts or a commit hook's refusal go to the agent with one button.

- Limits: when a session stops at the limit and its reset time is known, "Resume at reset" continues it in the same terminal once the limit resets (Purrdesk must stay open). The next queued prompt is sent, otherwise "continue where you left off". It does nothing if you carried on yourself, moved to another account or left unsent text in the terminal. A setting arms it for every session that hits the limit (off by default).
- Limits: every terminal that reached its limit gets its own line (only the first one did). After the window reloads, a session already moved to another account is no longer offered again.
- Accounts: with automatic switching on, a turn cut off by the limit now carries on by itself on the next account once the session is ready there: the queued prompts move along, otherwise "continue where you left off" is sent. Before, the session opened and waited.
- Accounts: closing the old terminal after a session moved to another account marked the moved session as ended, so its state, notifications and queued prompts stopped working in the new terminal.
- Changes window: when the branch would conflict, or a merge in that folder stopped on conflicts, "Let the agent resolve the conflicts" sends the prompt straight to the agent there. When a commit hook refuses the commit, "Let the agent fix it" sends its message. This, and review notes, also reach an agent whose terminal is not on screen (they failed when the window was opened from the project page).
- Changes window: prompts and review notes are no longer appended to text you typed in the terminal and did not send; you are asked first.
- Accounts: moving a session back to an account it had been on always continues the current conversation; closing the old terminal could make it resume an outdated copy. If that copy has messages of its own, it is kept beside it as a backup.
- Restore: when a session had moved to another account, the terminal on that account resumes it after a restart; before, the older terminal resumed an outdated copy.
- Clean start and "Resume session" keep plan mode, and a clean start of a private terminal stays private and opens in the same pane.
- Changes window: when the agent in that folder finishes a turn while the window is open, the refresh button says so; the list never changes on its own.
- Notifications: a session's error was announced only once, ever; a new error after a finished turn (such as the next limit) is announced again.
- Terminals: after `/clear`, the bar under the terminal kept showing the finished old session ("Done", its context use) instead of the new one, and automatic account switching at the threshold stopped working for that terminal.
- Switching a running terminal at the usage threshold waits while there is unsent text in it; the old terminal used to close with the text.
- Private mode: a template started with "Private" ticked opened an ordinary, recorded session. It now opens a private one.
- Worktrees: templates can be started in a worktree from its "Open" row; `{klasor}` is the worktree folder.
- Command palette: a command picked with the arrow keys stays selected when search results arrive; Enter could run a different one.
- Launch templates that could not be read once (connection lost at that moment) come back when the connection does; they used to stay hidden until restart.
- The notice after a threshold switch says the usage threshold was passed, not that the limit was reached.
- History and chat history: a session that is still open offers "Go to its terminal" instead of a resume button that only gave an error.
- Quitting: the confirmation says when queued prompts or sessions waiting for the limit to reset would be lost.
- Commits: a refusal from a Husky hook shows the hook's own message instead of Husky's closing line.

## 0.7.3 — 2026-12-23 (preview)

Two ways a worktree merge could lose your work are closed, a slow tool check no longer holds up the app at startup, and new tests drive the real Claude profiles inside PowerShell.

- Attention: a finished turn or an error you are looking at (its terminal is on screen, the window is in front and you are at the computer) no longer stays marked as waiting for you. Permission requests stay until you answer them.
- Worktrees: if a merge could not finish (for example a Git hook hung), undoing it could delete files an agent had staged in the same folder meanwhile, or abort a merge you had started yourself. It is now undone only when nothing else is staged; otherwise nothing is touched and you are told.
- Chat view: Enter pressed right after another prompt (while it is still being typed into the terminal) is no longer ignored.
- Worktrees: a merge no longer silently overwrites files Git does not track, including ignored ones like `.env`. It stops and lists them.
- Worktrees: exactly the commits you saw are merged, not ones an agent adds in between, and merging into the main folder says so when an agent is open there.
- Worktrees: linking node_modules warns that `npm ci` in the worktree empties the main folder's copy. Links inside `target` or `node_modules` no longer leave the folder behind when a worktree is removed.
- Startup: while tool versions were being checked, everything else waited (over ten seconds with a slow tool) and a setting changed meanwhile jumped back. Slow requests no longer hold up the others.
- Setup: the window about missing tools no longer opens on its own over running terminals when the tool check finishes late.
- Chat view: a prompt whose Enter did not go through, was cleared with Esc and sent again is no longer lost.
- Browser: Windows paths written after a backtick, bracket or comma are also kept from being shared with an agent.
- Titles: after `/clear` a tab and its history entry showed raw command tags; they are now named after your next prompt, and your own commands show as `/name arguments`.
- Shortcuts: going back to a default key no longer silently drops the shortcut that now uses it. Ctrl+ı and Ctrl+i are separate keys. The global shortcut shows when it could not be registered, with a retry; Ctrl+Alt+Space was removed because AltGr+Space triggers it.

## 0.7.2 — 2026-12-22 (preview)

Changes, notes and commits from inside a terminal, finished sessions that go on where they left off, and fixes found by a new end-to-end test that drives the whole app on Windows.

- Worktrees: when the main branch has moved on, its new commits can be brought into a worktree with one button (after you confirm). It does not start if there are uncommitted changes or conflicts.
- Terminals: the status bar has a "Changes" button that shows what changed in the folder the terminal works in, with commit and merge in the same window.
- Review notes: in the changes window, click a line number (or "Note on file") to write a note; all notes go to the agent in that folder as one prompt, or you can copy them.
- Worktrees: uncommitted changes can be committed from the changes window with a message. Only the files you see are committed (if the list changed meanwhile, nothing happens), files that look like they hold a password or key are pointed out, and nothing is pushed.
- Command palette: Codex can be started like the other tools, and typing finds each settings tab.
- Terminals: when a process ends, the pane offers "Open again" with the same tool, folder and account, and "Resume session" for a Claude or Codex session; a half-written prompt moves to the new terminal. In the chat view, a session that ended can be resumed in the same terminal.
- What's new: after an update, the home screen shows once what changed; the same list is in Settings next to the version.
- Images: Ctrl+V with a screenshot in the clipboard adds it to Claude Code, in the terminal and in the chat box.
- Drag and drop: dropping files on a terminal or the chat box writes their paths there (nothing is sent until you press Enter).
- Chat view: typing "/" also suggests your own commands and skills from the project and account folders (Claude), and your saved prompts (Codex).
- Chat history: a session keeps its first title; before, it changed to your latest prompt at every scan.
- Chat history: sessions that ran in a worktree now belong to their project, and continuing one opens it in that worktree. Before, they had no project and continued in the wrong folder. Worktree sessions of a hidden project are hidden too.
- Codex: sessions can be continued in a terminal from the chat history, and open Codex sessions continue after Purrdesk restarts, like Claude sessions. Sessions of every Codex account show their state (before, only the default account), and a session that was quiet for 30 minutes is linked to its terminal again when you continue it.
- Terminals: Shift+Enter starts a new line in an agent's prompt instead of sending it half-written.
- Terminals: resuming a session that ran in a worktree could open it in the vault folder when Windows writes the project's path in two ways (short names, junctions) or the session had just ended. It now opens where it ran.
- Terminals: keys pressed while a new terminal or pane is still opening are no longer lost.
- Review notes: notes written from a terminal's changes window go to the agent in that terminal. With several agents in the folder they could go to another one.
- Limits: after continuing on another account, the new terminal no longer shows "limit reached" because of the old message in the resumed conversation (with automatic switching on, this could move through all accounts). The offer to continue also goes away once the work goes on elsewhere.
- Terminals: "Seal and close" on a session that was just opened, or whose turn you interrupted, no longer waits five minutes and gives up.
- Terminals: switching tabs with the keyboard skips a tab that is being closed.
- Chat view: the first prompt in a newly opened session waited in the queue and was never sent. Sessions of other Claude accounts no longer stay at "Starting", or at "Working" after you interrupt them.
- Chat view: Enter on a fully typed "/" command sends that command, not a longer suggestion that starts the same.
- In-app browser: an address typed while the page is still opening is no longer lost, and switching tabs during that time no longer opens the page twice.
- Password vault: filling works on pages with long addresses (sign-in redirects), sites on shared hosts such as blogspot.co.uk and r2.dev are kept apart, and a click made by another program right after yours is refused.
- MCP tools: when a server's answer is too large, the message says so instead of "could not be read".

Known limits: this build passed the automated tests on Windows (the agents in them are simulated), but nobody has tried it by hand yet. The installer is not signed, so Windows SmartScreen may warn.

## 0.7.1 — 2026-12-22 (preview)

Worktrees from start to finish, your own shortcuts and a long list of fixes. 0.7.0 had no installer: GitHub's build machine moved to a newer Rust with a stricter check, so everything listed under 0.7.0 reaches you with this version.

- Worktrees: before merging, Purrdesk says whether a branch would conflict with the main branch and in which files. A clean branch can be merged from the changes window after you confirm; it does not start if either side has uncommitted changes, it is undone if git stops half-way, and nothing is pushed. If there are conflicts, you can copy a ready prompt for the agent.
- Worktrees: a new worktree can link node_modules and .venv from the main folder instead of installing them again (off by default).
- Shortcuts: every shortcut can be changed or turned off in Settings > Shortcuts, and an optional global shortcut brings Purrdesk to the front from any app (off by default). Split right is now Ctrl+Shift+D.
- Routines: pick a time and days instead of writing cron; interval units and clearer messages for mistakes in the form.
- Browse buttons: vault, code, import and export paths can be picked in the Windows dialog instead of typed.
- Projects: cards that cannot be listed are counted on the Projects page, with the line that is missing.
- Terminals: the place you were reading no longer moves while a background terminal prints, and is kept when you change pages. With many tabs open, the selected tab always stays in view and the mouse wheel scrolls the tab strip.
- Usage: the local cost estimate counted cached input at full price, so it was too high.
- In-app browser: Stop now really stops loading. Agents get complete screenshots (they were cut off), long page actions no longer report a lost connection, and pages with a backslash in their text can be read.
- Import: YouTube archives use the watch history instead of the search history, and dates are read correctly; the 1Password e-mail field is imported.
- Look: the danger button and old limit readings are readable in both themes, and settings tabs wrap in a narrow window.
- English: about 200 more error messages and the remaining labels are translated.

Known limits: this build passed the automated tests on Windows, but nobody has tried it by hand yet. The installer is not signed, so Windows SmartScreen may warn.

## 0.7.0 — 2026-12-22 (preview)

Design, worktree and reliability release: a redesigned interface, a prompt queue, worktrees managed inside the app, and an installer that upgrades in place.

- Design: the home screen, tabs, command palette, usage page and empty states are redesigned in the same black-and-white style, with consistent transitions, a short opening animation and a window title bar that follows the theme. The first-run setup is rebuilt.
- Prompt queue: in the chat view you can write the next prompts while the agent works; they are sent when the turn ends. The queue pauses when a turn is interrupted.
- Worktrees: create a worktree, open it with the tool and account you choose, see what changed in it (read-only diff) and clean up records whose folder is gone (this cleanup never deletes a folder or a branch).
- Accounts: choose a default account per project.
- Notifications: errors and warnings stay until you close them.
- Installer: running Setup over an existing installation now updates in place. Before, it called the old uninstaller, which removed Purrdesk's hooks, scheduled task, skill links and MCP entries. Uninstalling also works when the Python environment is damaged or the app is open.
- Fixes: emergency stop no longer races with starting terminals, frozen terminals can be closed, permission requests are cleared only by the agent that asked, and several focus, reconnect and account-switching problems are gone.
- Language: with no language chosen, a new installation follows Windows (Turkish or English); existing users keep their language. Setup, templates, project cards and error messages are available in both languages.

Known limits: the installer is not signed, so Windows SmartScreen may warn. Sending long prompts was checked with Claude Code but not with Codex.

## 0.6.11 — 2026-12-22 (preview)

Bug-fix release: about 30 fixes in chat history, agent status and the chat view. The installer has not been tried by hand on Windows yet.

- Chat history: a session could disappear from the archive when its file got only non-message lines; lost sessions come back if their original file still exists. Duplicates and empty sessions are no longer listed, forked Codex sessions no longer overwrite their parent, and token counts and cost estimates are no longer inflated.
- Codex: sessions are now linked to their terminal, so the chat view, tab dot and "go to terminal" work.
- Agent status: a turn stopped with Esc no longer stays on "running" or "waiting for permission"; an idle new or resumed session no longer counts as working; a routine interrupted by a restart no longer stays on "running".
- Chat view: no skipped messages in long sessions, parallel tool outputs go to the right step, and a prompt sent while reconnecting is kept.
- Terminals: splitting a resumed session no longer opens the same conversation twice, and splitting a worktree terminal stays in the worktree.
- Automatic account switching no longer opens a second terminal after a reload, and tries again when an account frees up.
- English: about 75 remaining Turkish strings are translated.

## 0.6.10 — 2026-12-21 (preview)

Chat view release: the experimental chat view gets the everyday tools you would expect from a chat app.

- Chat view controls: a Stop button interrupts the agent (sends Esc, the session stays open); Ctrl+Shift+M opens or closes the chat view in the focused pane; the chat button stays visible with a dot when the agent waits for you.
- Writing: the half-typed prompt is kept per terminal; "/" suggests common Claude and Codex commands; ↑/↓ in an empty box recalls earlier prompts; a button on your own message puts the prompt back in the box to edit and resend.
- Reading: copy any agent reply; context usage badge, with "Compact context" filling in /compact when it is high; the agent's plan (TodoWrite / update_plan) sticks to the top; interrupted turns are marked; tool steps show short file paths; message time on hover; while a permission prompt waits, the pending tool step is shown.
- Long sessions: "Older messages" loads earlier pages without jumping; Ctrl+F searches the loaded chat; "Copy transcript" copies it as Markdown.
- Chat history: Claude command tags and reminders are shown as readable text; "Continue in terminal" resumes a Claude session.
- The chat view also works on the project page terminal, and open chat panes survive page changes. "Needs you" items have an "Open in chat" button.
- English: the remaining short strings are translated.

## 0.6.9 — 2026-12-21 (preview)

Design and bug-fix release: a richer chat view and an English interface that is now nearly complete.

- Chat view: agent replies show headings, lists, quotes, inline code and bold; code blocks have a language header and a Copy button (with a fallback when the clipboard API refuses); assistant bubbles are labelled Claude or Codex; a "New messages" button appears when you have scrolled up. Long sessions now open on their latest messages even when the agent's state changes during the first load. Chat history uses the same formatted text.
- Settings: a failed save rolls back only that setting instead of every setting changed meanwhile.
- Routines: a one-time routine can no longer be saved without a time or with a past time (it would never run); interval, timeout and max-failure limits are checked in the form.
- Shortcuts: Alt+Left no longer navigates back while you type in a terminal or a text field.
- Search: typing "i" in project and import searches now also finds names that start with "I".
- English: about 230 more strings translated, including tooltips and screen-reader labels (home sentence and activity feed, agent rows, projects, sign-in status, launcher, sidebar, worktrees, setup, password vault, browser address and history, tour, shortcuts, limits and API details, quit dialog). Still Turkish: the system tray menu and messages that browser agents read.
- Repository: removed a Python build folder (egg-info) that had been committed by mistake.

## 0.6.8 — 2026-12-20 (preview)

Seven fixes from deeper sweeps of the chat view, split panes and themes.

- Chat view: prompts are no longer sent to a session that has ended or been interrupted (the terminal may be back at the shell); control characters such as ESC are stripped from prompts so a paste cannot break out of bracketed paste; Esc returns to the terminal and the prompt box takes focus; clear messages when the chat archive is off or the terminal runs Antigravity or OpenCode.
- Light theme: the dim layer on inactive split panes is lighter, so faint terminal colours stay readable.
- The interface language is read once instead of on every text lookup.

## 0.6.7 — 2026-12-20 (preview)

Bug-fix release for 0.6.6: nine fixes from a sweep of the new design, English interface and chat view.

- Chat view: archive scans are throttled (they ran on every agent state change), new messages appear in the same round, private sessions explain why there is no transcript, and the pane close button no longer covers "Back to terminal" in split tabs.
- Split panes: the divider keeps following the cursor after hitting the minimum size; sizes are saved when the drag ends instead of on every mouse move.
- English: agent states, durations, percentages and dates follow the chosen language; the password vault, browser history, API budget warnings, account setup, setup folders, vault write window and launcher labels are translated; desktop notifications follow too. The welcome wizard and import guide open in the interface language.
- Still Turkish: the system tray menu and a few small strings.

## 0.6.6 — 2026-12-20 (preview)

Experimental chat view and most of the interface in English.

- Chat view (experimental, off by default): Settings > Preferences > Chat view. Each terminal pane gets a chat button; a Claude or Codex session is shown as bubbles like Claude Desktop, tool steps fold into one line, and the prompt box types into the terminal. The terminal keeps running underneath and the classic view is unchanged. Permission prompts are still answered in the terminal.
- English: accounts, account switching, system, logs, chiefs, project page, API accounts, limits, launch templates, session history, worktrees and system components are translated. The password vault, browser history and a few long descriptions are still Turkish.

## 0.6.5 — 2026-12-20 (preview)

New look, English interface, coding-only home screen, plus 24 bug fixes from the 19 December sweep.

- Design "Mürekkep" (ink): black and white dominant palette with no blue or purple; flat surfaces, dot-grid desk, sliding nav indicator, cursor spotlight on cards, rolling numbers, ink-circle theme switch (View Transitions). Light theme is near-white. All motion follows Reduce motion.
- English interface: Settings > Appearance > Language (Türkçe / English / System). Shell, home, terminals, palette, launcher and connection screens are translated; some deeper settings pages are still Turkish.
- Terminal split: draggable dividers between panes (keyboard arrows, Home or double-click to equalize), sizes are remembered; focused pane gets a thin top line, unfocused panes dim slightly; pane toolbar buttons grouped.
- The Panels page (news, weather, today, inbox) is removed; Purrdesk is about coding now. Old `#/paneller` and `#/panel/...` links go to Home or Routines.
- Fixes: Codex sessions that leave the window no longer stay stuck, long Codex session lines over 64 KB keep the session, half-written usage lines are not lost, Welcome wizard keeps hand-edited profiles, vault read-only clients do not see user names, WhatsApp date order picked once per file, API account removal keeps keys if saving fails, worktree removal is safer, search paging fixed, update survives a file that became a folder, and more.
- Release gate runs on Node 22; without the signing key the build makes an unsigned preview instead of failing.

## 0.6.4 — 2026-12-18 (preview)

Bug-fix release: 25 fixes from an outside bug sweep of 0.6.3, plus two privacy hardenings in the vault template.

- Release flow: `public_esitle.py` lists and removes files deleted upstream from the public clone; daemon dev extras include `httpx`; `LICENSE_SHA256` matches the MIT text; stale `skills/.gitkeep` is no longer treated as public-only.
- Usage meter: Codex `token_count` events rewritten in place or copied into a forked session are counted once.
- Vault template: the `ozel/` hook resolves relative and `..` paths; vault tools answer `--help`; a fresh vault passes its own doctor check; `graf.py` keeps E4 decision headings out of the graph; backup restore test, project names with `#`/`[]`, alias links in summaries and the English ORKESTRASYON link are fixed; the hook installer keeps an existing `pre-push` hook.
- Other fixes: `kur.cmd` error block parentheses, browser address bar treats `host:port` as a host, skill downloader User-Agent follows `VERSION`, malformed vault import file gives a readable error, `tasi` secret scan reads UTF-16 text.
- Windows: vault template scripts write UTF-8 stdout/stderr, so they no longer crash on cp1254 consoles.
- Privacy hardening: the `ozel/` hook also blocks shell forms such as `cd ozel; ls`, `cd ozel&&ls`, `cd ozel|x`; `gate.py`, `vault_denetim.py` and `devir_paketi.py` share one amount pattern that also catches `USD 300`, `TL 500`, `10k TL`, `500 try` and amounts in words (`elli dolar`).
- Public README is now English; bundled skill count corrected to 46.

## 0.6.3 — 2026-12-17 (preview)

Kurulum artık tam ikinci beyin vault'u, şef masası ve orkestrasyon kurallarıyla gelir; 17 skill, 17 araç betiği, kaynak listeleri.

- Açık lisanslı 29 üçüncü taraf skill kurulum paketine eklendi (LICENSE + KAYNAK.md ile); lisansı belirsiz/kısıtlı olanlar `tools/skill_indir.py` indiricisine ve `docs/ucuncu-taraf-skilller.md` listesine ayrıldı.
- `skill_disa_aktar.py`: iki `KAYNAK.md` biçimi, CC-BY-4.0 tanıma, üçüncü taraf e-postalarını nötrleme ve politikayla dosya atlama desteği.
- Şef masası şablonları vault `sistem/ORKESTRASYON.md`, `AJAN-TALIMATI.md` ve alt ajan talimat şablonuna bağlı.
