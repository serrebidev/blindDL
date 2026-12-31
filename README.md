# BlindDL

A vibe-coded, screen-reader-friendly desktop media downloader for Windows, macOS, and Linux, built for fast music searches, dependable downloads, and full keyboard access.

[![Join SerrebiProjects on Telegram](https://img.shields.io/badge/Telegram-SerrebiProjects-2CA5E0?style=for-the-badge&logo=telegram&logoColor=white)](https://t.me/SerrebiProjects)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=for-the-badge)](LICENSE)

**Questions, bugs, or release news?** Join the [SerrebiProjects Telegram group](https://t.me/SerrebiProjects), the fastest place to get help.

More serrebi projects: [projects.serrebiradio.com](https://projects.serrebiradio.com)

## Features

- Downloads single videos, playlists, and whole channels from any link yt-dlp supports.
- Plays audio or video straight from a pasted URL, and previews search results before you commit to a download.
- Searches dozens of music services from one box, and saves tracks tagged, with cover art and synced lyrics where a service provides them.
- Searches Mixcloud for the DJ sets, radio shows, and long-form mixes none of the track-shaped services carry - on its own, and as part of a Music sites search.
- Searches MP3.pm, a long-lived free MP3 archive, as part of a Music sites search; its results carry the real file's size and a bitrate read off the file itself.
- Fills in the details a music site left out — album artist, track and disc numbers, year, genre, cover art, and the MusicBrainz ids a music library files by — from MusicBrainz and TheAudioDB. Turn it off in Settings, Downloads.
- Finds free ebooks, audiobooks, and Internet Archive media — old-time radio, live concerts, movies, and classic TV — from the same search box.
- Starts every selected music site concurrently on background threads, returns results as each site answers, and batches GUI updates so screen readers stay responsive.
- Asks supported sites for best-match, newest, or most-popular results, while clearly naming sites that cannot provide the chosen order.
- Opens multi-item links and album track lists as a checked list, nothing ticked to start with, and plays a clip or the whole of any track in it before you choose — one track at a time, or straight through everything you ticked, in the order you ticked it.
- Keeps results you are not ready to download on a Download queue tab, where they survive restarts, play on demand, and download whenever you say so.
- Plays a short sound when downloads finish and a different one when one fails, so the outcome reaches you from another window. Choose your own sounds, or switch them off, in Settings, Interface.
- Files a playlist, channel, artist page, album, or Internet Archive item into a folder named after it, so its tracks arrive together instead of loose among everything else. A single video still lands straight in the download folder.
- Keeps running and finished transfers in separate lists on the Downloads and Uploads tabs, and can clear the finished ones for you — see Settings, Downloads.
- Subscribes to playlists, channels, hashtags, and search pages with a per-feed order, then checks for and downloads new items automatically.
- Follows an artist by name, so their next record arrives on its own, as a record, in a folder of its own — and follows a Soulseek user, so anything they add to their shares arrives too.
- Runs as many simultaneous downloads as you choose, with no artificial limit.
- Cuts sponsor reads, intros, like-and-subscribe reminders and the non-music parts of music videos out of YouTube downloads using SponsorBlock's crowd-sourced markers. Tick the parts to cut in Settings, Downloads; nothing is cut until you do.
- Picks a stream by hand when a preset is not what you want. **Choose an exact stream...** on the URL tab lists everything a link offers in words - "720p MP4, H.264 with AAC, 1.2 Mbps, 45 MB" - best first, and downloads the one you choose exactly as the site serves it: nothing is re-encoded, and no saved format setting is applied on top of the stream you asked for. The row says which stream it is, so the same link downloaded twice is two files you can tell apart.
- Keeps the computer awake while anything is downloading or waiting to start, so a queue or a long playlist left running overnight is not cut off by the machine going to sleep. It lets go the moment the queue is empty, a queue you paused does not hold it, and it ends with blindDL, so a crash cannot leave a computer that will not sleep. Settings, Downloads turns it off.
- Writes the title, uploader, chapters and cover art into files from YouTube and the other video sites, and caps video resolution (Settings, Downloads, Maximum video resolution) so a download need not be a 4K file.
- Signs in to YouTube the way SmartTube and other TV apps do: Settings, Accounts, Sign in to YouTube shows a code to enter at google.com/device, and BlindDL never sees your password. The sign-in renews itself until you sign out or remove it from your Google account. Signed in, your subscriptions feed, Watch later, liked videos and history open from the URL tab and can be followed on the Subscriptions tab (youtube.com/feed/subscriptions, youtube.com/playlist?list=WL, youtube.com/playlist?list=LL, youtube.com/feed/history), so new videos from the channels you follow download on their own. Age-restricted and members-only videos still need browser cookies (Settings, Accounts, Browser cookies), because Google accepts TV sign-ins only from TV apps.
- Plays at the speed you choose, from half to three times normal, and remembers it. Podcasts, mixes and audiobooks over ten minutes long pick up where you stopped.
- Stops itself when you tell it to. On the **Playback** menu, **Sleep timer** pauses playback after 15, 30, 45 or 60 minutes, fading the sound out over a couple of seconds first, so a podcast in bed ends in silence instead of running on into the next chapter. The timer counts real time, so pausing or playing the next item of an album does not move it, and Stop turns it off. The Playback menu works from any tab: Play or pause (Ctrl+P), Stop, and the sleep timer, without leaving the list you are reading.
- Saves a readable text transcript beside a download when the site has English captions: every line once, with a new paragraph at each pause, for reading, searching or a Braille display. Tick **Save a text transcript of the captions** in Settings, Downloads; nothing is fetched when a site has no captions, and the words arrive after the media itself is safely saved.
- **More results** (Ctrl+Shift+M, or the button beside Stop) asks the sites that have further pages for the next ones and adds what comes back to the list already on screen, so a long search grows rather than being replaced. Only the sources with a page to move on to are asked - YouTube, SoundCloud, Deezer, Mixcloud, and those two inside a Music sites search - because four dozen music sites answering one page per query would fetch the same rows again. A book library, an indexer, an archive collection or a podcast directory says plainly that it has nothing further instead.
- Draws the audio description a video may have. **Find audio description...** on a download's own menu looks, in order of how far each can be trusted, for a described track the video carries (some do, and the site labels it), for a described version somebody published - described versions live as their own videos rather than as extra tracks, so this is a search, and only results that say they are described and share a word with the title are offered - and, when neither exists, for one made here. Making one needs the [Claude command line tool](https://claude.com/code); finding one that already exists does not.
- Makes a description when nobody has written one. Claude reads the picture at each change of shot - the cuts, rather than a fixed interval that either misses one or describes the same room five times - in order and a few frames at a time, so the description carries on from shot to shot instead of listing disconnected stills. It is saved beside the download as a text file to read and a timed file the player uses, and both say at the top that it is machine-made and unchecked by anyone.
- Reads that description out at its moment. Playing the file, the player says each line as the video reaches it; Settings, Interface, Audio description chooses whether it pauses the video while the words are read (the default), reads over the sound at about a third of the volume, or leaves the description alone. Seeking past a line leaves it behind rather than describing a picture that has gone.
- Picks a dropped Deezer transfer up where it stopped instead of failing it, and never leaves you with nothing for a track Deezer will only serve at a lower bitrate than you asked for: when your Deezer account cannot serve the quality you chose, blindDL takes the best stream the account can get -- 320, then 256, then 128 kbps -- rather than sending the download to YouTube.
- Saves a Deezer track as lossless FLAC even without a Deezer account: when no ARL is set, or the account cannot serve the track, blindDL finds the same recording on TIDAL by its ISRC and fetches TIDAL's FLAC (24-bit where TIDAL has it) through the public Rhythmax HiFi service, tagged with Deezer's details. Play full song uses the same stream. YouTube is still the last resort when the recording is not on TIDAL or that service is down.
- Includes a Library tab that finds and plays finished downloads, including media in subfolders.
- Updates its downloader components — yt-dlp and friends — from inside the app.
- When automatic updates are enabled, checks on startup and every 12 hours,
  downloads and verifies the release, waits for queued transfers to finish,
  installs it unattended after any Windows permission prompt, and restarts
  BlindDL without a Download update step. A failed post-exit update is not
  retried in a restart loop; Help, Check for updates retries it explicitly.
- Searches music by track title, album, playlist, or artist, and downloads a whole album or playlist as every track on it. Album rows say how many tracks are on them, so a single is not mistaken for a record.
- Opens the album or the artist behind any Deezer or Apple Music result, so a search is somewhere to browse from rather than a list that ends.
- Uses native controls, labeled fields, status-bar announcements, context menus, and complete keyboard operation.
- Text size reaches every window: View, **Bigger text** (Ctrl+Plus, or Ctrl+=), **Smaller text** (Ctrl+Minus, or Ctrl+the keypad's minus) and **Normal text** (Ctrl+Shift+N). The whole window is resized rather than a label here and there, dialogs opened afterwards match, and the size is remembered between runs.
- Speaks its status-bar announcements through NVDA, JAWS, and friends, and shows them on a Braille display, so a finished search or a failed download arrives on its own. Turn it off in Settings, Window.

Optional adult and account-based sites are supported and switched off by default; see [docs/optional-sites.md](docs/optional-sites.md) if you want them.

## Download and install

Grab the latest build from the [Releases page](https://git.serrebiradio.com/serrebi/blindDL/releases).

**Windows installer (recommended)**

1. Download `blindDL-Setup-vX.Y.Z-windows-x64.exe`.
2. Run it to install BlindDL and add it to the Start Menu.

The installer contains BlindDL's private Python runtime, yt-dlp, libtorrent,
and all Python application libraries. You do not need to install Python, pip,
or a torrent client. On first run, the Windows build obtains Deno, FFmpeg,
FFprobe, Node.js LTS, and VLC through WinGet.

An Installing media tools window opens while that happens. It names each tool
as its download starts and again when it finishes, and speaks every step, so a
setup that takes several minutes can be followed rather than waited out. Hide
closes the window and the installation carries on without it; the result is
spoken either way.

**Windows portable**

1. Download `blindDL-vX.Y.Z-windows-x64.zip`.
2. Extract it anywhere and run `blindDL.exe` — no installation required.

Keep `blindDL.exe` together with its `_internal` folder. The portable updater
replaces that whole folder so obsolete Python runtime files cannot survive an
update. It preserves unrelated files placed beside BlindDL and requests
administrator permission when the portable folder is in a protected local
location such as Program Files. Writable network locations work without that
prompt; a read-only location must be copied somewhere writable first. Windows
on ARM uses the published x64 build through Windows compatibility support.

The portable ZIP uses the same automatic background setup as the installer.
The update itself is applied by a small helper that outlives BlindDL: it waits
for BlindDL and anything it started to close, moves the old files out of the
folder, moves the new ones in, puts back anything of yours the release does not
ship, and starts BlindDL again. The extracted replacement and the helper's open
log are kept outside the folder being replaced, even when portable app data was
redirected into that folder. It moves the folder's contents and never renames
the folder -- a sync client, an open Explorer window, or the search indexer
holds a folder open without holding any file inside it, and a rename then fails
for as long as they are watching.
If a post-exit update fails, the old version is put back, BlindDL reports the
reason on the next start, and the verified download is kept for Help, Check for
updates to retry. Technical helper output, when there was any, is in
`%APPDATA%\blindDL\updates\windows-update-helper.log`; a successful
update leaves no log behind.

For a one-time manual recovery from an older updater, close BlindDL, extract
the new ZIP into a **new empty folder**, and run its `blindDL.exe`. Do not merge
the ZIP over the old folder: mixing two bundled Python runtimes can leave the
old version running. Settings and subscriptions remain in `%APPDATA%\blindDL`,
so they follow the new portable folder automatically.

Bundled components update together through BlindDL releases. Large Windows
media tools update through WinGet, so they are not duplicated inside every
BlindDL update. Release builds pull the current dependency and yt-dlp
pre-release versions before packaging them.

**macOS**

1. Download the `macos-arm64` DMG. blindDL is built for Apple silicon Macs only.
2. Open it and copy BlindDL to Applications.
3. On the first launch, you may need to choose Open from Finder because the first release is not notarized with a paid Apple certificate.

**Debian, Ubuntu, and Linux Mint**

1. Download the `.deb` matching your processor: `amd64` for most PCs or `arm64` for ARM computers.
2. Install it with `sudo apt install ./blinddl_*.deb`.

The Debian packages are built on Ubuntu 24.04 for current Debian-family distributions. `apt` installs their native media-library dependencies automatically; Python and pip are not required.

**Other Linux distributions**

1. Download the matching Linux `.tar.gz`.
2. Extract it and run `./install.sh`.

The installer sets BlindDL up for your user account and obtains native media libraries through apt, dnf, pacman, or zypper when needed. Packaged releases contain BlindDL's Python runtime. Windows obtains large native tools through WinGet; macOS packages contain their required media runtimes.

## Run from source

1. Install Python 3.12 or newer and Git.
2. Install dependencies: `pip install -r requirements.txt`
3. Launch it: `python main.py`

On Debian-family Linux, source developers install `python3-wxgtk4.0`, `python3-wxgtk-media4.0`, and `git` first, then create the virtual environment with `--system-site-packages`. Released builds need no Python: BlindDL provisions Deno, FFmpeg, Node.js LTS, and VLC in a background worker through WinGet on Windows, Homebrew on macOS, or the Linux system package manager. The Linux `.deb` declares the native packages as dependencies and the portable installer installs them automatically. Deno has a user-local fallback that needs no administrator access. An operating-system authorization prompt can still appear when Linux or macOS requires permission to install system software.

## Searching

The Search source combo box switches between music, books, audiobooks, podcasts, and the Internet Archive's radio, music, movie, and TV collections. **Music sites** searches everything at once - four dozen music sites, Deezer, Side B, and Mixcloud - while **YouTube**, **SoundCloud**, **Mixcloud**, **Bandcamp**, **Apple Music**, and **Deezer** each search one service on their own. **Podcasts** searches Apple Podcasts, gPodder, fyyd, and Podverse together, merges duplicate feed addresses, and shows which directories found each show. Press Enter on one podcast result to reconstruct its current and archived episode list, where individual episodes or the whole history can be played or downloaded. Every source searches its sites in parallel and fills the list as they answer, and the result columns rename themselves to suit — a podcast search reads Podcast, Publisher, Directories, Episodes, Feed URL.

**Search type** decides what counts as a match for a music search: Best match, Track title, Album, Playlist, or Artist. Track title and Artist match that field alone, so an artist search cannot be answered with a song that merely mentions the name. **Album** returns whole releases instead of tracks — pressing Enter on one opens the same checked list used for playlists and queues every track you tick. Nothing is ticked when the list opens, and Preview and Play full song work on the track you are reading, so you can listen through a release and keep the two tracks you wanted. Preview ticked and Play ticked take the ticks instead: they play straight through every ticked track, in the order you ticked them, moving on by themselves as each one ends, so four songs picked off a twenty-track reissue can be heard as the running order you chose before you commit to the download. Stop ends the run; playing a single track ends it too. Every album row also says how many tracks it holds, which is what tells a record from a single without opening either. **Playlist** does the same for playlists, which were previously reachable only by naming an artist on one — a playlist is usually called after a mood, a decade, or an occasion instead. Deezer and Apple Music are the two sources with a catalogue to search this way; on the Music sites choice an album or playlist search therefore asks Deezer alone rather than burying a handful of releases under several hundred tracks, and the status announcement says so. Book, torrent, Internet Archive, and Soulseek searches have no such fields, so the control is switched off for them.

**Order** changes the request sent to each site: Best match, Most recent, or Most popular. It therefore changes which page of results arrives. **Sort by** only rearranges the rows already in the list, so it takes effect the moment you choose it. Not every provider exposes every order; BlindDL keeps that provider's best-match results and names it in the status announcement instead of pretending a locally rearranged page is the requested search.

Source, Search type, and Order describe the *next* search rather than starting one, so you can walk each list to the option you want without a search running underneath you or the focus jumping into the results. Press Enter — from the query box or from any of those lists — or choose Search when you are ready. Enter while a list is open belongs to that list: it picks the option being read and nothing else, so opening a combo box with Alt+Down, arrowing to what you want and pressing Enter never starts a search.

Whole albums download into a folder named for the artist and the album, and an Artist search files what you download from it under that artist's name, so a release arrives together instead of a track at a time among everything else.

Apple Music M4A and ALAC downloads can use **gamdl 3.9.1 or newer** when it is installed separately. BlindDL finds `gamdl` on PATH, the `BLINDDL_GAMDL` environment variable, and common pip/venv locations. Gamdl runs as its own process so its PlayReady dependency stack does not force BlindDL to downgrade its newer cryptography libraries. Gamdl 3.x uses the Apple Music cookies file; gamdl 5.x uses its own saved Apple Account login, set up once with `gamdl auth` in a terminal. If gamdl is not available, BlindDL keeps using its built-in Apple Music downloader, which tries modern AAC and falls back to legacy AAC. MP3 output always uses BlindDL's built-in path because gamdl does not produce BlindDL's MP3 presets. With no Apple Music cookies file set, Apple Music downloads use a free fallback: the catalogue metadata identifies the track by ISRC, TIDAL supplies the lossless recording, FlacMusic supplies a free lossless match when TIDAL does not have it, and a YouTube Music match is used when both fail. That recording is saved in the chosen output format. Settings also has an Apple Music storefront code for searches and links without a country code.

A result's own context menu turns its album and artist back into places to go rather than two columns to read. **Show album tracks** replaces the list with the release that track came off, in running order, so you can check what is on it before queueing any of it; on an album row it opens the same list without downloading anything. **Show artist's releases** lists everything that artist has out — albums, EPs, singles and compilations alike, each row saying which it is and how many tracks are on it — and any of those opens as its own track list in turn. **Go back to previous results**, Alt+Left, or Backspace steps back out one level at a time, all the way to the search you started from. Deezer and Apple Music results have a catalogue behind them and offer this; a file found on a music site has an artist's name and nothing to look it up in, so it is not offered.

**Mixcloud** is where the DJ sets, radio shows, and hours-long mixes are, and none of the track-shaped services carry them. Its rows are credited to the host who put the mix together rather than to an artist, and the Duration column is worth reading there more than anywhere else: it is the difference between a three-minute edit and a four-hour set. Mixcloud's own search takes a query and nothing else, so asking for newest or most popular gets its best match and the announcement says so - Sort by still rearranges what arrived.

Books prefer EPUB and plain text over scanned PDFs, land in a `Books` subfolder, and open in whatever reader you already use. Audiobooks download as a folder of numbered chapters and resume where they stopped if you cancel. One Internet Archive item is often a whole series, so choosing a single result opens the same checked list used for playlists.

**The Download queue tab** (Ctrl+5) is a shelf for what you found and are not ready to download. Ctrl+Shift+Q, the Add to download queue button, or the result's context menu puts the selected rows on it, with everything the search knew about them. They stay there across restarts; Preview and Play full song work there exactly as they do in the results list, so you can decide later and by ear. Download selected or Download all hands them to the Downloads tab and takes them off the queue, and Delete removes a row without downloading it. An album kept this way stays one row until you ask for it, so a whole discography can be shelved in one press.

Ctrl+Shift+S chooses which sites each source searches, and newly supported sites are enabled automatically. Book searches ask Library Genesis directly and Memory of the World's federated Calibre libraries, and Library Genesis results resolve through the public LibGen mirrors. Z-Library is in the book search too: its catalogue answers without an account, and downloading from it uses your own Z-Library sign-in — Settings, Accounts, Z-Library, where blindDL keeps only the session the site returns and never your password.

## File hosting links

Paste a public share into the **URL** tab and press Enter. BlindDL recognizes these links automatically and saves the original files without converting them. For a direct HTTP or HTTPS file link from another site, select **Original file** before downloading. This mode requires a file response and cannot turn an arbitrary web page into a download.

- MEGA files and folders, including links to a file or subfolder inside a share. Include the full link with its # key. BlindDL decrypts locally and verifies each file.
- OpenDrive public files and folders (including od.lk links), MediaFire files and folders, Pixeldrain files and lists, SwissTransfer transfers, and Filebin bins. For multiple files, choose individual entries or **Select all**. MEGA, MediaFire and OpenDrive keep nested folders.
- Public file links from HotLink.cc, Dropbox, Google Drive, OneDrive, pCloud, Yandex Disk, Sendspace, Upload.ee, Krakenfiles, Buzzheavier, Workupload, TmpSend, Send.cm and 1fichier. WeTransfer downloads the whole transfer.
- Direct files from Catbox, Litterbox, file.io, transfer.sh, GitHub release assets, Hugging Face resolve links and SourceForge project files. Direct archive links ending in .zip, .7z, .rar, .tar, .gz, .xz, .bz2 or .iso also work automatically.

BlindDL also checks public download pages for free download forms, countdowns and file links on hosts such as Katfile, Drop.download, DailyUploads and Userscloud. It downloads files itself. No pyLoad or JDownloader installation is needed. A recognized host may still require a browser or an account.

For IcerBox, paste a single file link. BlindDL checks whether the file is available for free and waits through the countdown. Premium-only files and downloads that require a CAPTCHA are unsupported.

For The Last Shelf, paste a book link from thelastshelf.org: the address with the book open, which ends in #b= followed by the book's code. BlindDL asks The Last Shelf's catalog which torrent holds the book and downloads only that book's file out of it, so **Download torrents in blindDL** needs to be on in Settings; with it off, the whole torrent's magnet opens in your own client instead. A book that exists only inside a bundle torrent — one big archive holding thousands of books — cannot be taken out of the bundle yet. The Last Shelf cannot be searched from BlindDL: its search asks for a human check in a browser, so only links work.

Host limits still apply. Password prompts, sign-in and CAPTCHA challenges are unsupported. Resuming a paused file starts that file again. The local queue stores share URLs and MEGA file keys so it can retry downloads. Keep queue data private. If you use Soulseek, check your library sharing settings before downloading private files.

## Podcast archiver

Tools, **Podcast archiver** (Ctrl+Shift+P) reconstructs a podcast's complete feed history. Paste a podcast RSS or Apple Podcasts link into the ordinary URL tab and BlindDL opens the archiver automatically; the Download and Play URL buttons both recognize it. You can also choose **Podcasts** on the Search tab or open the tool directly and type a name. BlindDL searches Apple Podcasts, gPodder, fyyd, and Podverse in parallel, merges duplicate feed addresses, and identifies the matching directories in the accessible results list. The current feed is always read first. **Include Wayback Machine feed history** then finds up to 5,000 unique old copies of every discovered feed URL, reads them concurrently, and merges their playable episodes into one newest-first list.

Long-running shows often move between podcast hosts. The archiver follows the live HTTP redirect, `itunes:new-feed-url`, and Atom self and next links as a bounded graph, checking the history of each newly discovered feed address. Copies are deduplicated by GUID and media URL, with title plus publication date bridging the case where a host move changed both. The live enclosure is preferred when it still exists. Readable snapshots are cached locally, so a later scan reuses them instead of asking archive.org again; a failed or unavailable snapshot is reported without losing the episodes recovered from the other versions, and **Stop** cancels a long scan.

The episode window uses the same keyboard-accessible checked list and player as albums: move to any episode to preview or play it, press Space to tick it, play the ticked episodes in the order chosen, or use **Select all**. **Download selected** queues the ticks together in a folder named after the podcast. Back in the archiver, **Save combined RSS** writes the deduplicated history as a standard RSS file for a podcatcher. Turn Wayback history off when only the current feed is wanted.

Source checkouts also expose the reconstruction as a script:

```
python -m blinddl.podcast_archiver RSS_OR_APPLE_URL -o podcast-archive.xml
```

Add `--current-only` to skip archive.org or `--max-snapshots N` for a shorter initial scan. The four default directories are credential-free, and the archive scan talks directly to the Internet Archive, so no Backfeed, Podcast Index, or Podchaser account is required.

## Soulseek

Soulseek is an optional peer-to-peer backend. Enable it and enter an account on the **Soulseek** Settings page, or use **Sign in or sign up** there: Soulseek registers an unused username during its first successful login. Once connected, Search gains four Soulseek-only choices for music and audio, movies and video, books and documents, and `.torrent` files. The ordinary Music, Internet Archive, book, torrent, YouTube, and adult choices continue to search only their named sites, avoiding duplicate and unrelated peer results. Each Soulseek result identifies the peer, shows its remote folder, and reports its free-slot, queue, and average-speed information. Its context menu can download the file or its whole containing folder, browse the peer, send a message, add the peer as a friend, grant upload priority, view the peer's profile, or follow them so anything they share next is downloaded on its own. **Copy URL** produces a reusable `slsk://user/shared/path` link. Paste a file link into the URL tab to queue it directly; a folder link ending in `/` reads that folder and its children, lets you choose the files, and keeps their folder structure. Downloads use Soulseek's remote queue and report progress, speed, ETA, errors, and cancellation in BlindDL's Downloads tab.

Soulseek downloads use the ordinary BlindDL download folder. That Library folder is shared publicly by default, including files completed while BlindDL is running. The Settings page can turn Library sharing off or add any number of other shared folders. Peers who share nothing themselves are refused your files by default; **Refuse uploads to users who share nothing** on that page turns this off, and friends and free-slot priority users can always download from you whatever they share. It also controls the public and obfuscated listening ports, UPnP forwarding, connection obfuscation, simultaneous upload slots, upload and download limits, the result cap, stalled-transfer timeout, and the public profile description. A transfer whose state, byte count, and queue position all stop changing for that long is aborted and retried automatically; set the timeout to zero to wait indefinitely. Sharing and uploads continue while BlindDL is hidden in the system tray and stop on File, Exit.

Enabling Soulseek also adds **Chat**, **Messages**, and **Friends** tabs. Chat lists available and remembered rooms, accepts any typed room name, joins and leaves public rooms, and creates or joins an invited private room when **Private room** is checked. Room and direct-message transcripts, joined rooms, private-room choices, friends, and free-slot priorities are restored on the next run. On Messages, selecting a message addresses your next message to that person: Tab once from the transcript and the message field is named for them, so focus it, type, and send. Friends has the friend list with presence status on its own tab; selecting a friend addresses Messages at them, Enter on a friend goes straight there to write, and friends can be added and removed from that tab. Browse opens an accessible folder tree and file list with a local filter; folders can be navigated in either view, and both views offer file and recursive-folder downloads. Profile, message, friend, and free-slot-priority actions are available there too.

The **Uploads** tab immediately after Downloads combines live Soulseek uploads from shared folders with torrents that are still seeding. It shows the service, peer, progress, speed, and torrent ratio. Downloads and uploads both accept multi-selection, and their context menus offer the actions that apply to the selected states: start or resume, pause, cancel or stop, restart, open or show data, remove history, delete with data after confirmation, clear finished items, select all, and clear selection. Both tabs are split in two: what is still running is the whole of the first list, and **Finished downloads** or **Finished uploads** below it holds what is over, so a long history is never arrowed through to reach a live transfer. **Clear finished downloads and uploads automatically** in Settings, Downloads empties those sections as transfers complete; downloads that failed or were cancelled are kept either way, so their error can still be read, and a torrent that is still seeding keeps its row until seeding stops. The download queue is saved atomically: active downloads resume as queued work after a restart, paused downloads stay paused, Soulseek keeps its transfer cache, and completed torrents that were still uploading are reattached to libtorrent's resume data. Re-adding a known completed download skips it while its output still exists; if that file was deleted, blindDL queues it again. Re-adding a failed or cancelled partial resumes its existing queue row. Stopped seeds stay stopped.

## Torrents

The Torrents source searches Knaben, The Pirate Bay, EZTV, Nyaa, Torrents-CSV, LimeTorrents, BitSearch and the Internet Archive at once. Archive torrents are the dependable ones: every item is seeded by the Archive itself, so they download at full speed even with no other peers, and one torrent brings a whole item rather than a single file. Tools, My torrent indexers adds your own Prowlarr or Jackett instance, which is how private trackers are reached — that tool already holds the login and the passkey, so BlindDL never stores a tracker password.

A chosen torrent opens in whatever BitTorrent client you already use. Tick **Download torrents in BlindDL** in Settings, Torrents and BlindDL downloads it itself instead: progress, speed and the swarm's seed and peer counts appear in the Downloads tab, and finished files land in the Library with everything else. It offers to install libtorrent the first time you switch it on.

That page also holds a separate folder for torrents, download and upload speed limits, how many run at once, the peer connection limit, seeding limits by ratio and by time, the incoming port and whether the router is asked to forward it, encryption, sequential download for playing a file before it finishes, and a SOCKS5 or HTTP proxy for swarm traffic. Seeding carries on after a download finishes, under those limits; Stop seeding on the Downloads or Uploads tab ends it early.

BlindDL joins swarms as the current qBittorrent release, which is what trackers that check the client expect to see. The version is looked up from qBittorrent's own releases once a day, and Settings can pin a particular one.

## Subscriptions

The Subscriptions tab follows something and queues whatever appears there next. **Follow** in the Add subscription dialog says what that something is, and the field beneath it is renamed to match.

**Link** is a playlist, a channel, a hashtag page, or a search results page — a `watch?v=...&list=...` link subscribes to the playlist rather than the one video — plus the equivalents on the other sites yt-dlp supports. Shorthand works too: `@handle`, `#hashtag`, a bare playlist id, or a channel id. Deezer and Apple Music playlist links are read by those catalogues rather than by yt-dlp, which cannot open them at all.

**Artist** follows a person's releases rather than their tracks. Type their name — "Daft Punk" is enough, and their catalogue page is found for you — or paste a Deezer or Apple Music link to it. Each new record is downloaded as a record, into a folder named `Artist - Album`, so a release arrives together instead of as loose tracks among everything else; a discography is never flattened into several hundred rows. Everything already released counts as seen when you follow someone, so following brings their next record and not their back catalogue.

**Soulseek user** follows what somebody shares. Anything they add afterwards is downloaded into a folder named after them, keeping the folder they shared it in, so a new album stays an album. Files they have locked are left alone, and files they stop sharing are forgotten rather than downloaded again.

Anything already on screen can be followed where it is, without typing its name again: the results list's context menu offers **Follow this artist** on any Deezer or Apple Music row, **Follow this playlist** on a playlist row, and **Follow this user** on a Soulseek row, and the Soulseek browser has a **Follow user** button next to View profile. None of them change tabs — the subscription is made where you are.

Subscribing to a channel by its plain address follows every tab it publishes, so nothing is missed. Hashtag and search feeds can follow Best match, Most recent, or Most popular. Most recent is the default for new subscriptions so a changing trend list does not hide new uploads; existing subscriptions retain their previous best-match behavior until changed. BlindDL reads only the top 100 entries of these ranked feeds, and already-seen items are never queued twice. Channels and playlists keep their natural published or owner-defined order because YouTube does not expose the same feed sort for them.

The Subscriptions tab's **Sort by** control changes only how subscriptions are displayed. It can group by title, by what each one follows, or by site, show recently checked or stale feeds first, rank by tracked-item count, or put enabled feeds first; background checks still use the saved subscription order. Use a subscription's context menu to change its feed order later — an order is a question about a feed, so it is offered for those alone.

**Download existing items** in the Add dialog queues what is listed right now — the newest 100 items of a feed, every release an artist has out, or a user's whole share — so leave it clear to start from now on. Channel and playlist subscriptions inspect the newest 100 entries on each refresh, so even channels with years of uploads subscribe promptly without repeatedly crawling their complete history. Set **Update interval (hours)** directly on the Subscriptions tab and press **Apply interval**; Ctrl+Shift+C checks everything immediately.

## Building

The default release path runs the credential audit, complete tests, frozen self-test, and native packaging on each maintained build machine. On Windows, install the requirements plus PyInstaller and pytest, then run `build.bat`. For releases, run `ssh wsl-build bash -s -- vX.Y.Z < tools/build_linux_remote.sh` from Windows (local WSL, debian:trixie container) or, on a Debian 13 machine, use a fresh checkout and run `tools/build_linux_release.sh`; it creates a clean release virtual environment, links only Debian's native wxPython package into it, verifies dependency consistency, and writes the x64 tarball and Debian package to `release/`. macOS is a secondary leg that builds on a hosted runner when that account is reachable. Ordinary source builds can still call `python tools/build_release.py` directly.

Complete builds verify that libtorrent imports before PyInstaller starts. The
Windows `build.bat` release path always reinstalls the newest compatible wheel
from `~/libtorrent-build/wheels`, even if a different libtorrent build is
already importable. Set `BLINDDL_LIBTORRENT_WHEELHOUSE` to use a different
wheelhouse. The Windows `Libtorrent Weekly Update` task and Linux's
`/etc/cron.d/libtorrent-wheel` keep these wheels on the latest stable
libtorrent release and test each one in a clean virtual environment before it
can be used by a release build. Their source-controlled entry points are
`tools/update_libtorrent_windows.ps1` and
`tools/update_libtorrent_linux.sh`.

Release artifacts are built and self-tested on their target operating systems. Windows x64 is built on the maintainer's Windows machine, Linux x64 is built on `serrebiradio.com`, and a secondary hosted runner builds the Apple-silicon macOS DMG when that account is reachable. The Windows and Linux frozen self-tests remove every developer Python path; Linux additionally runs with an empty executable search path. A release is rejected unless its packaged executable identifies its embedded Python and imports its bundled libtorrent.

Because several machines build one release, nobody publishes it by hand.
`scripts/publish_release.py` owns that last step against the Forgejo release:
it checks the draft carries every platform artifact, verifies each checksum
listing names files the release actually carries, and only then takes the
release out of draft and confirms it is latest. Its `--sweep` mode catches a
complete release still sitting in draft and fails loudly once a draft has
been incomplete for a day. A draft is invisible on the
Releases page and skipped by the `/releases/latest` endpoint the in-app
updater reads, so one left behind hides a finished release from everybody —
which is what happened to v0.24.24. To hold a draft back deliberately, put
`<!-- no-autopublish -->` in its body. To publish or check one by hand:

```
python scripts/publish_release.py v0.24.25 --check-only
python scripts/publish_release.py v0.24.25
```

## Keyboard shortcuts

- Ctrl+1 / 2 / 3 / 4 / 5 / 6 / 7 — URL / Search / Downloads / Uploads / Download queue / Library / Subscriptions tabs
- Ctrl+8 / 9 / 0 — Soulseek Chat / Messages / Friends tabs when Soulseek is enabled
- Ctrl+L — jump to the URL field
- Ctrl+F — jump to search
- Ctrl+P — play or pause the player, from any tab (Playback menu; Stop and the sleep timer are there too)
- Ctrl+Shift+M — more search results, from the sites that have further pages
- Ctrl+Plus, Ctrl+Minus, Ctrl+Shift+N — bigger, smaller and normal text size (View menu)
- Ctrl+O — open the download folder
- Ctrl+, — open Settings
- Ctrl+U — check for updates (Help menu)
- Ctrl+Shift+C — check all subscriptions now
- Ctrl+Shift+Q — keep the selected results on the Download queue tab
- Ctrl+Shift+S — choose which sites are searched
- Ctrl+Q — exit for real, even when closing is set to hide in the tray

## The system tray

Closing the window and minimizing it both put BlindDL in the system tray. The high-contrast blue **B** icon shows a notification when the window hides; click it once, press the global hotkey (Ctrl+Alt+B unless changed in Settings, Interface, Window behavior), or launch BlindDL again to restore the existing window. (Windows+B used to be suggested here, but on Windows 11 that combination belongs to the system and can never reach an application.) Windows may place new notification icons in its tray-overflow menu until you pin them. BlindDL never hides if Windows has not confirmed that its tray icon was installed. Queued downloads, uploads, seeding torrents, chat, and subscription checks keep running while it is there. Closing means every way Windows closes a window, including Alt+F4 and the system menu. File, Exit and Ctrl+Q always exit for real, as does Exit on the tray menu, and the two hide behaviours can be switched off in Settings, Window.

Only one BlindDL instance runs per user. Starting it again does not create a duplicate download queue or duplicate Soulseek connection; it brings the already-running window back from the tray.

## Config and downloads

Settings and subscriptions live in `%APPDATA%\blindDL` on Windows, `~/Library/Application Support/blindDL` on macOS, and `${XDG_CONFIG_HOME:-~/.config}/blindDL` on Linux.

Temporary search files stay under the platform configuration directory and are cleared at startup, so only finished downloads land in your chosen download folder.

A link that holds more than one thing — a playlist, a channel, an artist page, an album, or an Internet Archive item — downloads into a subfolder of that folder named after it, and a subscription files what it publishes under the feed's own name. Anything asked for on its own goes straight into the download folder as before.

## Contributing

Pull requests are welcome. If BlindDL has been useful to you, open a PR with a fix or feature and I'll review it.

## License

BlindDL is under the [MIT license](LICENSE) — use it, change it, redistribute it, or package it for a distro repository, no permission needed. Every source file carries an `SPDX-License-Identifier: MIT` header so packaging tools can pick the license up automatically.

Bundled dependencies keep their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Community and support

Report bugs and request features in [Issues](https://git.serrebiradio.com/serrebi/blindDL/issues). For questions, feedback, and release news, join the [SerrebiProjects Telegram group](https://t.me/SerrebiProjects).

## Credits

See [CREDITS.md](CREDITS.md) for where the ideas behind this project came from, and the third-party projects it builds on.
