# Chat and compare

## Chat

- **+** next to the message box adds files, photos, documents and saved knowledge, and switches tools on for this chat. Files and
  photos may be 20 MB together: text, code, PDF with text, JPEG, PNG and WebP. Photos need a model that can see.
- **Documents** stay in the chat, and answers show where they found something. Documents go only to local models. More about
  them: [Library](workspace.md#documents).
- **Project folder** lets the model work in one folder: read only, or also change files. See [Tools](tools-and-profiles.md#tools).
- You can edit a message, press **Try again**, or choose **Continue in a new chat**. Earlier versions stay.
- **Stop** keeps the part that was written. If the connection breaks, look at the saved chat before you try again: a tool may
  already have done its work.
- **All chats** searches, renames, exports and imports chats. Drafts and the look of the page are kept in your browser.
- The model menu under the message box has **Where my messages go**: it shows who receives them.
- The menu of an answer has **Run details** (connection and times). A saved message has **Remember this**, which adds it to your
  memory after you have checked it.
- For tqLLM connections, **Settings > Connections > Check hardware** shows temperature and load if the server reports them.

### More models in one chat

**Turn into a Room** in the chat menu makes a [Room](rooms.md) from the chat. With **Keep this as a chat with peer review** it
stays a chat: the other models comment, and the lead writes one answer. Press the names above the message box to change the people
or the lead.

**Review** sets when the others are asked: **Always use team**, **Lead only**, or **Auto for complex prompts**. Auto asks them for
long messages (800 characters or more), code blocks, and words such as debug, audit or compare. The page says how many answers to
expect.

## Compare

1. Press **Compare > Compare with another model** and choose a model.
2. Send one question. Every window answers it.
3. **Keep this one** goes on with one answer.

Two windows are the normal view. **Settings > Chat > Expert controls** adds speed numbers, options for each window and up to four
windows. The windows may use the same model with different settings. If the answers are web pages or drawings,
**Compare > Preview answers side by side** shows them together.

## Smart Compare

Two profiles answer the same question, and you do not see which is which. **You decide which answer is better.** tqArena does not
judge the answers.

1. Switch on **Smart Compare** in **Add-ins**. It is then in the **Compare** menu.
2. Save two [model profiles](tools-and-profiles.md#model-profiles). They may use the same model with different instructions.
3. Write a question and press **Get two answers**.
4. Read A and B, then vote: **A is better**, **B is better** or **Tie**. Now the profiles, models and times appear.

- The two answers wait for your vote, also when you leave the page or reload it. **Skip** deletes them without a vote. A comparison
  is listed under **Chats** only after the vote, because a chat shows the names.
- The order is random. The models answer one after the other, so they do not slow each other down. Untick the box to run them at
  the same time.
- **Saved questions** keeps questions in sets. You can always start a set with the same first profile, in this browser.
- **Votes** counts wins, ties, losses and the mean time in your last 25 votes. Open an earlier vote to read it again. Comparisons
  that failed are counted separately.
- **Use the first profile in a chat** starts a new chat with your question. Nothing is sent until you press Send.

## Previews

Web pages, SVG drawings and three.js scenes open next to the chat, cut off from the rest of tqArena. three.js is part of tqArena,
so scenes made with it need no internet. **Change** asks the model for a change, and earlier versions stay in the list. **Code**
shows the code, and **Download** in the menu saves one file. **Settings > Chat** says whether previews open by themselves.

## Speed numbers

**Expert controls** show the time to the first word, reading and writing speed, and tokens. Each number says where it comes from:

- **Measured by the model server** when the server sends its own times.
- **Estimated** when the server only sends token counts, and tqArena measures the time.
- **Missing** when the server sends neither. tqArena does not count pieces of the stream as tokens.

A longer answer is not a fair speed test. Use the same settings on both sides, and nothing else running.
