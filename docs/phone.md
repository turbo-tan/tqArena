# Use tqArena on your phone

The models stay on your computer. The phone only shows the page, so nothing has to be installed on it.

<a href="clips/phone.mp4"><img src="clips/phone.webp" alt="A Room on a phone" width="260"></a>

## At home, in the same Wi-Fi

tqArena answers only on its own computer until you set a password.

1. Stop tqArena, then choose a name and a password (at least 12 characters):

   ```sh
   tqarena --init-vault
   ```

2. Start it for your network. Write the address of your computer in place of `192.0.2.10`:

   ```sh
   tqarena --production --host 192.0.2.10 --port 7860
   ```

3. Open `http://192.0.2.10:7860` on the phone and sign in.

From the source folder, write `uv run tqarena` in both lines. Your address is in the network settings of the computer.
If the page does not open, the firewall of the computer may block port 7860.

> Without https, others in the same network could read along, also your password. Do this only in a network that you trust. With
> your own certificate tqArena serves https itself, see [Production](production.md#https-without-a-proxy).

## On the way

Do not open the port in your router. Use a private network such as WireGuard or Tailscale between the phone and the computer, or
[https with a proxy](production.md#https-reverse-proxy).

## Good to know

- The button at the top left opens the list of chats and Rooms.
- The message box is one line. Tap it to write.
- Keep a chat open until its answer is there: when the page closes or the phone sleeps, the answer can stop. What was written stays,
  and **Try again** asks once more. Rooms and tasks run on the computer and go on without the phone.
- After a restart of tqArena, sign in once more: until then your settings are locked.
