# Pictures in chat (generate_image)

Ask "draw a ..." in a chat, or in a Room with a person whose model profile has **Pictures** on: the model calls
`generate_image`, and the picture appears in the answer and is kept as an attachment of the conversation.

![A picture of a fox, made by Qwen-Image on this computer](screenshots/picture.png)

- Pictures come from a local tqLLM engine's `POST /v1/images/generations` (OpenAI images shape, `b64_json` PNG), i.e.
  `tqserve --model <chat model> --image-model <image model>` . No public tqLLM release can do this yet, also not
  the one that `tq-arena[engine]` installs: it needs a tqserve that has `--image-model`. Only local tqLLM engines are used,
  never a hosted service.
- **Asking:** write what you want ("Draw a picture of a red fox"). tqArena notices the request and gives the model the
  picture tool for that message; nothing has to be ticked. For other languages switch on **Pictures** in the + menu.
- **Without a picture server** nothing is sent: a card above the message bar says what is missing and offers **Set up
  pictures**, **Draw it with code** (the chat model writes an SVG drawing, which opens in the preview) or **Send as text**.
- **Setting it up:** Set up pictures (from that card, the + menu, or Add-ins, Pictures). It looks at 127.0.0.1:8087 by
  itself. Otherwise enter the address, press Test, then Use this server. The server can be separate from the chat model:
  `tqserve --image-model <image model folder> --port 8087`.
- Which engine: the address you saved (config `"image_server"`), else config `"image_engine": "<engine id>"`, else the
  first tqLLM engine.
- Pictures are offered only when that server answers and lists an image model (`/v1/models`, capability
  `image_generation`). When it stops answering, the page says so and offers the setup.
- Drawing with code never goes to the picture server: when a message names three.js, WebGL, SVG, an HTML canvas, a Python
  plot and the like, pictures are not offered for that message and the model writes the code.
- Sizes: 1024x1024 (default), 768x768, 512x512, 1024x768, 768x1024. A call may take up to 180 s (the first one loads
  the image model).
- In a Room: when nobody there may make pictures yet, the card offers **Let NAME make pictures**. One press switches
  Pictures on in that profile and sends the message to that person.
- Under the picture: Enlarge, Make another (in a chat it sends the same words again, in a Room it asks the same person), Download.
- Code: `tq_arena/image_gen.py`, `static/ui/pictures.js`; tests `tests/test_image_gen.py`, `tests/test_image_gen_e2e.py`.
