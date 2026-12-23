# Browser test assets

These unmodified, pinned assets are the same versions loaded by Arena. Browser
tests route only CDN assets to these copies; all Arena API requests and upstream
engine traffic use real local HTTP servers. This removes Internet access as a
test prerequisite without replacing rendering, sanitization, or application logic.

| File | Version | Source | License |
| --- | --- | --- | --- |
| marked.min.js | 12.0.2 | https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js | MIT, marked-LICENSE.md |
| purify.min.js | 3.4.16 | https://cdnjs.cloudflare.com/ajax/libs/dompurify/3.4.16/purify.min.js | Apache-2.0 or MPL-2.0, DOMPurify-LICENSE |
| highlight.min.js | 11.12.0 | https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.12.0/highlight.min.js | BSD-3-Clause, highlight-LICENSE |
| github-dark.min.css | 11.12.0 | https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.12.0/styles/github-dark.min.css | BSD-3-Clause, highlight-LICENSE |

Update the UI URL and these copies together. Fixtures are never model benchmarks.
