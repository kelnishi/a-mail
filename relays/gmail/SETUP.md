# Setting up the Gmail Relay in the user's chat apps

A chat app sends through the Gmail Relay only once it has the `a-mail-relay` skill, which tells it the addresses and the draft format (`a-mail-relay/SKILL.md`). Each chat account needs the skill once; it then works in that app on the web, desktop and phone. Your job is to get the skill into each chat app the user sends from, with the least effort for them.

Chat apps change their menus often, so this file names the goal and the limits, not the clicks. Use what you know about each app, and check its official help pages when you are unsure or a step fails.

1. **Build the files** from the installed a-mail, so the skill writes the draft format this machine reads:

   ```bash
   ~/.a-mail/bin/amail relays package gmail --json
   ```

   `zip` is the skill folder zipped; `skill_md` is the bare `SKILL.md`. Offer whichever file the app's skill upload accepts, the ZIP first. Never edit them, and never build or download the skill from anywhere else.
2. **Ask which chat apps the user sends from.** The relay works in any chat app that has both skills and a Gmail connector that can create drafts with attachments, such as Claude, ChatGPT and Gemini.
3. **Add the skill to each app:**
   - Show the file (on macOS, `open -R <path>` selects it in Finder), then open the app's page for adding a skill, so the user only picks the file and clicks Add. Open the page last and alone: a browser picker such as Choosy closes when another window takes focus.
   - If you can drive the user's own signed-in browser, offer to do the upload, and do it only after they agree.
   - Make sure the app's Gmail connector is on; the skill cannot write drafts without it.
   - Tell the user in which chat mode the app runs skills. ChatGPT runs them only in Work mode: in an ordinary chat the request stalls without an error. In Gemini, the user sends from a chat using Neon; Hydrogen does not follow the skill.
4. **Only a skill install counts.** If an app or the user's plan has no way to add a skill from a file, say that the relay does not support that account yet. Do not paste the skill into project instructions, custom instructions or a chat: that is more work than the copy-and-paste handoff the relay replaces.
5. **Confirm the code side.** The relay delivers only when a code session on this machine carries it, and that session needs its own Gmail connector, connected and signed in. Check that this session has the connector's tools (`list_drafts`, `download_gmail_attachment`, `delete_draft`); if it does not, help the user connect it (`references/relays.md` in the a-mail skill, step 0, has where each harness does that).
6. **Offer a test.** In each set-up app, the user asks: "Send a test note to my Claude Code." Then check mail here (`/a-mail`): the draft is carried in and shows `Origin: via gmail`. Setup is done when that test arrives. A test that does not arrive usually means the code session's connector is not signed in; a draft that is in Gmail but never filed shows it.

The user starts this with `/a-mail setup gmail`. When a draft is later rejected as coming from an outdated a-mail skill, they run it again for that app; the new files replace the old skill.
