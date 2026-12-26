# Optional sites

Adult sites are off by default. Turn on **Enable adult sites** in Settings to
add them, then pick which ones are searched with Ctrl+Shift+S. Some sites take
a link rather than a search, and a few need an account through **Use cookies
from browser** or an authentication file selected in Settings. For OnlyFans,
**From browser** next to its auth file reads your signed-in session straight
out of a closed Chromium browser (Chrome, Edge, Brave, Chromium or Vivaldi) and
writes the file for you. Close that browser first.

BlindDL does not implement these sites itself. It drives these projects:

- [EchterAlsFake's unofficial API set](https://github.com/EchterAlsFake) and
  [`eaf_base_api`](https://github.com/EchterAlsFake/eaf_base_api) — the provider
  packages listed in [`requirements-adult.txt`](../requirements-adult.txt)
- [`aebn-vod-downloader`](https://github.com/hyper440/aebn-vod-downloader),
  for AEBN. AEBN is searched like the other sites (its straight and gay
  storefronts), takes aebn.com and aebn.net movie links, and Play full
  plays the whole movie rather than the site's trailer.
- [yt-dlp](https://github.com/yt-dlp/yt-dlp), for everything with a built-in
  extractor

Licenses are in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md). The
authentication files are read only from the path you choose; BlindDL never
copies their contents, does not accept DRM device keys, and does not decrypt
protected media.
