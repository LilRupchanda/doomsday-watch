# Doomsday seat watch (v4): "can I still get a seat?" on Discord, every 2 minutes

Every 2 minutes this bot opens the **Avengers: Doomsday** page on starcineplex.com on Dhaka time. It reads every date from **20 December** to 14 days ahead (the 7-day strip by clicking its tabs, later dates through the site's "Pick date" calendar) and sorts every show into one of three groups:

- **Open:** the time button can be clicked, so seats can still be booked.
- **Sold out:** the site marks it sold out or unavailable, or it disappears from the list before its start time (2 checks in a row, so a slow page load is not mistaken for a sell-out).
- **Started:** the show has begun. It counts neither way.

## What you get on Discord

| Message | When | Push |
| --- | --- | --- |
| ✅ **SEATS AVAILABLE** | A date gets open shows, or a sold-out show opens up again. Lists the open shows with branch, hall (type and size) and price. | Yes |
| ❌ **ALL SOLD OUT** | A date that had open shows has none left. | Yes |
| **SELLING OUT** | Some shows on a date sold out but others are still open. Lists what is still open. | Silent (set `LOUD_SELLING_OUT=1` for a push) |
| **BD RELEASE UPDATED** / **WATCHER IS BLIND** | The release line changes / the page can't be read 3 times in a row | Yes |
| Watching… | First run: every date marked ✅ open, ❌ sold out or not listed yet | Yes if anything is open |
| Daily check-in | The same overview, once a day | Silent |

Example:

```
SEATS AVAILABLE: Avengers: Doomsday · Sun 20 Dec
3 shows open now. Whole day: 3 open of 4 shows · 1 sold out · 3 branches open
SKS Tower
– Hall 2 (Atmos, 264 seats): 11:00 AM 3D ৳800 · 7:30 PM 3D ৳800
Bashundhara City Shopping Mall
– Hall 1 (Premium, 248 seats): 4:15 PM 2D ৳600
Book: https://starcineplex.com/movies/avengers-doomsday#showtimes
```

**"Open" means bookable, not a seat count.** The public list shows whether a show can be booked and each hall's total seats. The exact seats left are only on each show's seat map, under `/shows/`. The site's robots.txt asks bots to stay out of those pages, so this bot does not open them. One caveat: the site has not shown a "Sold out" label on any show the bot has read so far. If a sold-out show stays clickable, the bot can't tell, and you'll find out on the seat map. That is why a show that disappears also counts as sold out.

**Settings** go in `.env`: `FROM_DATE` (use `2026-12-19` to include the 19th), `TO_DATE`, `BRANCHES` (for example `Bashundhara,SKS`), `LOUD_SELLING_OUT` and `INTERVAL_MINUTES`.

---

## Hosting: free, always on, every 2 minutes

A 2-minute check needs a machine that never sleeps. GitHub Actions is out: its schedule can't run more often than every 5 minutes, and GitHub's terms do not allow its hosted runners to be used for work unrelated to the repository's own software, which this is.

| | Option | Catch | Verdict |
| --- | --- | --- | --- |
| **1** | **Oracle Cloud Always Free**: an Arm (Ampere A1) Ubuntu VM with 1 core and 6 GB | Sign-up asks for a card to verify you (Always Free resources are not charged). Free Arm capacity is sometimes unavailable in a region; try again later or pick another region at sign-up. | **Use this** |
| 2 | **Google Cloud e2-micro** in us-central1, us-east1 or us-west1 | Needs a billing account (card). Only 1 GB of memory, so the setup script adds swap; checks are slower. Use a standard disk, no static IP, and set a $1 budget alert. | Fallback |
| 3 | Any computer at home that stays on (an old laptop, a desktop, a Raspberry Pi 4) | Has to stay on and online | Fine if you have one |

Oracle's tiny AMD "Micro" VM (1 GB) also works with swap, but it may take longer than 2 minutes per check. Use the Arm VM.

### Step by step on Oracle (about 45 minutes the first time)

**1. Discord bot (10 min)**

1. https://discord.com/developers/applications → **New Application** → name it `Doomsday Watch`.
2. **Bot** tab → **Reset Token** → **Copy**. This is your bot token. Treat it as a password.
3. **OAuth2 → URL Generator** → tick **bot** → open the generated URL.
4. In Discord make a private server (**+ → Create My Own → For me and my friends**) and add the bot to it with that URL.
5. **Settings → Advanced → Developer Mode** on. Right-click your own name → **Copy User ID**.
6. Right-click the server icon → **Privacy Settings** → **Direct Messages** on.

**2. Oracle VM (20 min)**

1. Sign up at https://www.oracle.com/cloud/free/ and pick a home region close to you (Singapore or Mumbai, for example).
2. **Compute → Instances → Create instance.** Image: **Canonical Ubuntu 22.04**. Shape: **Ampere VM.Standard.A1.Flex**, 1 OCPU, 6 GB. Keep the "Always Free-eligible" label in view.
3. Under **Add SSH keys**, choose **Generate a key pair** and download the private key.
4. Click **Create**, wait until it says **Running**, and copy the **Public IP address**.

**3. Put the bot on it (15 min)**

From your laptop's terminal (Mac: Terminal; Windows: PowerShell):

```
ssh -i path/to/the-key.key ubuntu@PUBLIC_IP
```

Then on the VM. The easiest way to get the files there is to put this folder in a GitHub repository first. A public one is fine, because your token never goes in the files:

```
git clone https://github.com/YOUR-NAME/doomsday-watch.git
cd doomsday-watch
bash deploy/setup-vm.sh          # first run creates .env and stops
nano .env                        # paste token and user ID; Ctrl+O, Enter, Ctrl+X to save
bash deploy/setup-vm.sh          # installs, sends a test DM, starts the bot
```

**4. Check it**

```
.venv/bin/python watcher.py --show     # prints every date with branches, halls and times
journalctl -u doomsday-watch -f        # live log; Ctrl+C stops watching, not the bot
```

Compare the `--show` output with the site in your browser. The bot restarts itself after a crash or a reboot. To stop it: `sudo systemctl disable --now doomsday-watch`. To change settings: `nano .env`, then `sudo systemctl restart doomsday-watch`.

---

## Testing on your own computer

```
pip install -r requirements.txt
playwright install chromium
cp .env.example .env         # fill it in
python watcher.py --show     # what the bot reads now, nothing sent
python watcher.py --dry-run  # one check, messages printed instead of sent
python tests.py              # built-in tests, no internet needed
```

## Load on the site, and limits

- One check opens one page and switches between about 15 dates, one after another, with images, fonts and video blocked. At 2 minutes that is about 720 page visits a day. For a lighter load, set `TO_DATE` closer or `INTERVAL_MINUTES=3`.
- The calendar pick is checked every time. If a date can't be selected, that date is marked "could not read" and is never mistaken for "no shows".
- If Star Cineplex redesigns the page, you get **WATCHER IS BLIND** rather than silence. Send Claude the log and the reader can be updated.
- So far this has been tested on a mock that copies the live page's structure. The live page's own markup was read on 17 Dec. Your first `--show` on the VM is the real test.
