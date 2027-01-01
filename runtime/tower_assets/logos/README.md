# Provider marks

Used only to show which company's model an agent runs on. The first three marks were supplied by AJ on 18 Dec 2026; the Grok mark was added at his request on 21 Dec 2026.

- claude.svg: Claude logo (Anthropic).
- openai.svg: OpenAI Blossom, black, cropped to the mark from OAI_OpenAI-Blossom_Black.svg (OpenAI brand files).
- gemini.svg: the Gemini spark, taken from Google_Gemini_logo_2025.svg (Wikimedia Commons, extracted from Google's About Gemini page) with the wordmark removed.

- grok.svg: the Grok mark (xAI), from [Lobe Icons](https://github.com/lobehub/lobe-icons/tree/master/packages/static-svg/icons), unchanged. It is drawn in black on the badge's white ground.

- kimi.svg (Moonshot AI), deepseek-color.svg (DeepSeek), qwen-color.svg (Qwen, Alibaba) and mistral-color.svg (Mistral AI): also from [Lobe Icons](https://github.com/lobehub/lobe-icons/tree/master/packages/static-svg/icons), unchanged. Added on 22 Dec 2026 for the larger model pool.

The Claude, OpenAI, Gemini, Grok, Kimi, DeepSeek, Qwen and Mistral marks are trademarks of their owners. Ledger's Lab's Apache 2.0 licence does not cover them.
The following licence applies to the five Lobe Icons files: grok.svg, kimi.svg, deepseek-color.svg, qwen-color.svg and mistral-color.svg.

MIT License

Copyright (c) 2023 LobeHub

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Ledger's Lab's own logo

- ledgerslab.svg: the website's mark and outlined wordmark (ledgerslab-web `src/components/Logo.tsx`), dark ink, for light grounds.
- ledgerslab-light.svg: the same in light ink, for dark grounds.
Inside Quadrahelm the logo is inlined in the HTML and takes the text colour.

## Quadrahelm's logo Bible

The one guide to Quadrahelm's logo (AJ, 31 December 2026). It replaces the Space Grotesk drawing approved on 19 December, `quadrahelm.svg`, which nothing used any more. The Ledgers Lab logo has its own Bible, [docs/ui-bible](../../../docs/ui-bible/README.md), and nothing here changes it.

![The set, on dark and light](quadrahelm/the-set.png)

Row 4 of the picture shows three ways to sit the two logos together. AJ chose A.

| Use | On dark | On light |
| --- | --- | --- |
| **The word**: the menu, panel titles and anywhere the name is a title | `quadrahelm/word-on-dark.svg` | `quadrahelm/word-on-light.svg` |
| **With Ledgers Lab**: the top of a screen and sign-in, when there is room | `quadrahelm/with-ledgers-lab-on-dark.svg` | `quadrahelm/with-ledgers-lab-on-light.svg` |
| **The short "Q."**: where the word doesn't fit | `quadrahelm/short-on-dark.svg` | `quadrahelm/short-on-light.svg` |
| **App icon** | `quadrahelm/icon-dark.svg` | `quadrahelm/icon-light.svg` |
| **Browser tab**: the same "Q.", larger on its tile, so it reads at 16px | `quadrahelm/tab-icon.svg` | the same file |
| **Link preview**: the picture WhatsApp, Slack and others show when someone shares a link | `quadrahelm/link-preview.png`, drawn from `link-preview.svg` | the same file |

- **Lettering:** Inter Tight 600, letters set 4% tighter. The files hold outlines, so no font is needed. Don't type the logo in another font.
- **The square:** always `#7B93FF`, 0.3 of the letter size, on the baseline after the last letter, flat, with no glow.
- **Ink:** `#F6F6F3` on dark, `#0E1130` on light. The icon tiles are `#08090A` and `#F6F6F3`.
- **With Ledgers Lab:** Ledgers Lab first, a thin line, then Quadrahelm. Ledgers Lab is always its real logo, never typed. On a phone the top of the screen shows the Quadrahelm word alone.
- **Never** use the four blocks on their own as Quadrahelm's logo. They belong to Ledgers Lab.
- **In a sentence** ("Ask Quadrahelm…") the name stays ordinary text.
- **Around it:** headings are Space Grotesk 600 and body text is Inter.
- **To change it:** edit and run `quadrahelm/make.py`, which draws every file from the same letters and square.

The app's own screens still use the earlier marks. They move to these files in a separate change.
