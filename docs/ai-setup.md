# Configure Arena with AI setup

Connect and test your first model, then switch on **Setup helper** in **Add-ins** and
choose **Open**. Choose the engine/model that will help you. Opening the dialog
does not call a model; Send does. The model must support function/tool calls.
For example:

- "Explain thinking levels and help me save a careful coding profile."
- "Mark this model as vision-capable; its server supports image input."
- "Register this MCP plugin disabled, and explain how to enable it safely."

**Suggested changes** shows requested values and before/after settings. **Apply changes** saves them;
Discard leaves settings unchanged. Starting a new or changed enabled stdio MCP
plugin needs explicit approval of its command and arguments. Arena registers
plugins using its existing MCP client; it does not download packages for you.
The card in Add-ins has a Test. Model capabilities are declarations, not proof
that the provider supports them; use Test in Settings > Connections and a real task to verify.

Never paste credentials into chat. Existing secrets and plugin arguments are
hidden from the assistant. Enter new API keys, headers and environment secrets
in Settings > Connections or on the card in Add-ins. Config changes retain existing credentials.

Setup chats and review state survive reload and expire after 24 hours. Close or
Stop cancels an active reply. A stopped model cannot apply a proposal. If settings
change elsewhere, ask for a new proposal before applying. Wait for other active
replies to finish before Apply. UI preferences local to your browser remain in
the usual toolbar/settings; this version configures engines, profiles, search
and MCP registration, rather than automating clicks or running a shell.

Implementation: [design](ai-setup-design.md). The two setup tools run inside
Arena's existing function-call loop. No additional MCP service or package is
required, and no unrestricted external settings listener is exposed.
