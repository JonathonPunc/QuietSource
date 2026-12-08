# Quiet Source on Tails

Tails runs from a USB stick, sends everything through Tor, and forgets everything at shutdown except what you keep in its encrypted **Persistent Storage**. This guide puts Quiet Source into that Persistent Storage so it's there every time, ready to use offline-installed and Tor-only.

**You need:**
- **A USB stick of 64 GB or more.** Tails itself needs 8 GB, and the AI models take 3–6 GB each.
- **A computer with enough memory for the model.** Tails keeps everything in memory, the AI model included, and it usually can't use the graphics card. Measured on Tails 7.18:

| Model | Memory used in total (Tails included) | Computer to use |
|---|---|---|
| `qwen3:8b` (best results) | about 13 GB at peak (measured) | **16 GB of RAM or more**: on 12 GB it ran out |
| `qwen3:4b` | about 8 GB (estimated) | 8–12 GB of RAM |

With too little memory, Tails stops the app part-way through a research run. The app now checks before starting and warns you.

**Expect it to be slow:** without a graphics card a Quick research took 30 minutes in testing (8 processor cores), most of it the model writing and checking the report. Nothing needs to be watched while it runs, and research keeps going if the vault auto-locks.

---

## 1. Install Tails

Follow the official instructions at **https://tails.net/install/**. Download Tails from tails.net only, and verify the download as the page explains.

## 2. Create Persistent Storage

1. Start Tails from the USB stick.
2. Open **Apps → Tails → Persistent Storage** and create it with a strong passphrase.
3. Turn on at least: **Persistent Folder**, **Additional Software** and **Dotfiles**.
4. Restart Tails and **unlock Persistent Storage** on the Welcome Screen.

## 3. Install the system package the app needs

1. On the Welcome Screen, under **Additional Settings**, click **+**, choose **Administration Password** and set one (only for this session).
2. Connect to Tor, open **Apps → System Tools → Console** and run:

   ```
   sudo apt update && sudo apt install python3-venv
   ```

3. When Tails asks, choose **Install Every Time**. They'll then be reinstalled automatically at each start.

## 4. Get the bundle (on your normal Linux computer)

### Option A: download a release (easiest)

1. On the project's [GitHub Releases page](https://github.com/Quiet-Source/QuietSource/releases), download `quiet-source-tails-<version>.tar.gz` and `quiet-source-tails-<version>.tar.gz.asc`.
2. Check the download is genuine before opening it. Get the project's public key and fingerprint as described in step 6, then:

   ```
   gpg --import release-signing-key.asc
   gpg --verify quiet-source-tails-<version>.tar.gz.asc quiet-source-tails-<version>.tar.gz
   ```

   It must say **Good signature** with the published fingerprint.
3. Unpack it: `tar -xzf quiet-source-tails-<version>.tar.gz`
4. **Add the AI models.** They're too big for GitHub, so the release comes without them. With [Ollama](https://ollama.com) installed on this computer:

   ```
   ollama pull qwen3:8b && ollama pull nomic-embed-text
   cd quiet-source-tails && bash add_models.sh qwen3:8b nomic-embed-text
   ```

   Use `qwen3:4b` instead of `qwen3:8b` if the computer you'll run Tails on has less than 16 GB of RAM (see the table at the top). Always include `nomic-embed-text`. The installer checks every model file, so a damaged copy is caught.

### Option B: build it yourself from the source

In the project folder (with the app set up as in the README):

```
tools/tails/build_bundle.sh ~/quiet-source-tails qwen3:8b nomic-embed-text
```

This makes a folder with everything Tails needs, models included. Use `none` instead of model names for a release bundle without models. To let others check a bundle you built, sign it (create the key once with `tools/release/create_signing_key.sh`):

```
tools/release/sign_bundle.sh ~/quiet-source-tails
```

## 5. Copy the bundle onto the Tails stick

Copy the bundle folder to a second USB stick or external drive. Then, in Tails (with Persistent Storage unlocked), copy it from there into the **Persistent** folder in the Files app.

*(Alternative for experienced users: plug the Tails stick into your normal computer, unlock its encrypted TailsData partition in the Files app with your Persistent Storage passphrase, and copy the bundle into its `Persistent` folder.)*

## 6. Check the bundle is genuine

A bundle could be altered on its way to you. The signature proves who made it, **but only if you get the public key from somewhere other than the bundle**.

1. Get the project's public key from [`keys/release-signing-key.asc`](https://github.com/Quiet-Source/QuietSource/blob/main/keys/release-signing-key.asc) on GitHub, and its **fingerprint** from the README there. Check the fingerprint against at least one other place the project publishes it. Don't use any copy that came with the bundle. The fingerprint is:

   `DF3A FC11 1610 1B56 36EA  89E6 2B46 91E5 CEBC 059C`
2. In Tails, open **Console** in the folder holding the bundle and run:

   ```
   gpg --import release-signing-key.asc
   gpg --verify quiet-source-tails/SHA256SUMS.asc quiet-source-tails/SHA256SUMS
   ```

3. It must say **Good signature**, and the fingerprint it prints must match the published one exactly. (A warning that the key "is not certified with a trusted signature" is normal.)

If it says **BAD signature**, or the fingerprints differ, don't install it.

The installer checks the signature again and refuses a bundle that doesn't match.

## 7. Install it

In Tails, open **Console** and run:

```
cd ~/Persistent/quiet-source-tails
bash install.sh
```

It first checks the bundle wasn't damaged in copying, then installs into `~/Persistent/QuietSource`. Nothing is downloaded.

## 8. Use it

Open **Apps → Office → Quiet Source**. The first time, it asks you to create your vault passphrase. Your research is stored encrypted in `~/Persistent/QuietSource/vault`.

On Tails:
- **Tor is enforced by Tails itself**, for everything. The app's own sandbox isn't needed and isn't used.
- **Maximum privacy** is the default. Don't switch to Balanced on Tails: Tails blocks connections that don't go through Tor anyway.
- **"Retry blocked sources without Tor"** won't work on Tails, by design.
- If **Persistent Storage isn't unlocked**, the app warns you that your research will be lost at shutdown.

After installing, you can delete the bundle folder (`~/Persistent/quiet-source-tails`) to free space.

## Updating

Build a new bundle on your normal computer, copy it over, and run `bash install.sh` again. Your vault and models are kept.

---

## First-time checks (please report back)

These haven't been tested on a real Tails stick yet:

1. **Does the app open?** (needs `gir1.2-webkit2-4.1` from step 3)
2. **Does it list your model** in "Privacy and model"? If not, Tails' firewall may be blocking the local Ollama service. In Console, try: `curl --noproxy '*' http://127.0.0.1:11434/api/tags`
3. **Does a Quick research finish?** Note how long it takes.
4. **After a restart,** is the app still in the menu, and does your vault still unlock?
