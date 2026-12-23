# Model profiles, tools and Docker

A profile belongs to an engine ID and exact model ID. Engine default resolves to its
configured model ID; if none is configured it has a separate empty-model scope.
It contains a name, generation parameters, system prompt and selected tools. It is stored by
Arena in data/model_profiles.json, independent of conversation history and browser storage.

The existing Parameters popover starts with a compact scope line (engine / model), then a
profile selector and icon actions: Save, Save as new, Delete. Below it, a status line says
Unsaved chat settings, Saved profile or Modified. Existing parameter fields follow.
Selecting a profile explicitly applies its settings to that pane. Switching models clears the
profile selection and loads that model's saved default if configured; it never carries the old
model's settings silently. Set as model default is an explicit checkbox. New chats/reloads use
the selected model's default unless the conversation already has explicit saved parameters.

Tools are scoped per pane/model alongside parameters. A collapsed **Tools for this
window** section in the Parameters popover selects tools for just that pane. The composer + menu edits tools for its
current targets; in comparison mode that may be all panes. Model profiles save those tool IDs.
Server connection credentials are separate global tool configuration, never in a profile.
MCP settings offer HTTP URL + secret headers or stdio command + argument array + secret env.
Save & connect shows discovered tools; toggling that server offers those tools to the model.

Mobile retains the existing dark, compact composer and icon actions. Profile controls stay
inside the Parameters popover; no new permanent header row consumes chat height. Desktop
uses the same controls. Accessible labels and visible save/modified status prevent ambiguous
chat-only vs persistent edits.

Docker uses locked dependencies, a non-root user, persistent /data volume, host-engine mapping,
HTTP health check and no inference GPU requirement. stdio MCP programs must be available
inside the container; HTTP MCP works across the configured network. No host Docker socket is
mounted. Profiles, sessions and tool settings survive recreation of the Arena container.

Gates: backend profile CRUD/validation/persistence tests; MCP stdio/HTTP transport tests;
Playwright model switching/new chat/reload/profile save and tool selection on mobile/desktop;
container build/recreation; real model-driven DuckDuckGo search with tool_call, fetched sources,
tool_result and final answer; real MCP model call. Fixture results are not live-model evidence.
