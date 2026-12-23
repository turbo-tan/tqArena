# 4. Add a small, inspectable MCP tool

Goal: connect the repository's word-count tool and observe a real tool call.
The example counts supplied text; it does not need files, network access or keys.
Only the owner can register plugins. Do this in your normal local development
instance, with a model that declares tool-call support.

1. Open [the tool source](../../plugins/mcp/text_tools.py) and read it.
2. Open **Add-ins > Add tool server > Try the text tools example**. The form is filled in:
   the name and one command line, the Python of your tqArena and that file.
   ([server.example.json](server.example.json) shows the same as another app would write
   it: change the paths, then paste it under **Advanced** in the form.)
3. Read the command, tick **I trust this program** and choose **Start and add**. Nothing
   starts before that. The card says **Ready** and names the tool.
4. Choose **Test**. Then press **+** in a chat and switch the tool on (or save it in a model profile).
5. Send:

```text
Use text_tools__word_count to count the words in this exact text: red green blue
Report the tool's result and do not count it yourself.
```

The tool result should be `3`. Expand the tool call to inspect its arguments and
result. If the model replies without calling it, you have not verified the tool
round trip. Check the model's tool capability and the current tool selection.

Try empty text (0 words), then switch the card off: the program ends. Granting a plugin is a trust
choice: a different stdio plugin may execute commands or access host files.
Registering a command does not install a package or prove it is safe.
