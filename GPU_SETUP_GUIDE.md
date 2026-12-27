# GPU engine – set-up guide (for non-software users)

The DTC app on your laptop can send the heavy work (the Tool / Mould pack) to a remote computer with a GPU.
This is **optional**. When the GPU engine is **Off**, the app works exactly as before: everything runs on your laptop.

You can choose one of two remote engines:

| | Free Colab | Google Cloud |
|---|---|---|
| Cost | Free (Google limits the hours per day) | Pay per hour while the server is on (T4 + 8-CPU machine: roughly ₹50–80 per hour; check Google's price page) |
| Start | You open a notebook and press *Run all* | One click: **Start GPU** in the app |
| Best for | Trying it out, a few jobs | Daily use |

In both cases the engine **switches itself off** 10 minutes after you close the app, or after 30 minutes without a job.
It never stops in the middle of a job.

> **Keep secrets safe.** The API key, password and service-account file are saved only on your laptop (in
> `DTC_Data\config`, so an update keeps them). They are never sent to GitHub and are in no backup. Do not email or share them.

---

## Part A – Free Colab (no server to create)

**What you need:** a Google account, and **Google Drive for desktop** installed on your laptop
(download it from drive.google.com, sign in, it shows your Drive as a disk, e.g. `G:\My Drive`).

1. **Make the job folder.** In Google Drive, make a folder named `DTC_GPU_jobs` in *My Drive*.
   On the laptop it appears as `G:\My Drive\DTC_GPU_jobs` (the letter may differ).
2. **Make a GitHub read-only token** (the app's code is private):
   GitHub → your picture → *Settings* → *Developer settings* → *Personal access tokens* → *Fine-grained tokens* →
   *Generate new token* → Repository access: *Only select repositories* → choose the DTC repository →
   Permissions: *Contents: Read-only* → *Generate*. Copy the token and keep it safe (you paste it in step 4).
3. **Open the notebook in Colab.** Go to colab.research.google.com → *File* → *Upload notebook* →
   choose `gpu_worker/DTC_GPU_Worker.ipynb` from the app folder. Then *Runtime* → *Change runtime type* → **T4 GPU** → *Save*.
4. **Run it.** *Runtime* → **Run all**. Allow access to Google Drive when asked. When it asks for the GitHub token,
   paste the token from step 2 and press Enter. The first time takes about 5 minutes (it installs the programs).
   The last cell keeps running – that is correct: it is waiting for jobs.
5. **Connect the app.** In the app: **Admin → GPU Settings** →
   Mode: **Free Colab** → *Google Drive job folder*: `G:\My Drive\DTC_GPU_jobs` → **Save** → **Test connection**.
   The light turns **green (Ready)** within about a minute.

Colab notes: keep the Colab browser tab open. Free Colab stops after some hours or when idle; just open the notebook and
press *Run all* again. **Stop GPU** in the app tells the notebook to stop after its current job.

---

## Part B – Google Cloud T4 server (one-time set-up, about 30 minutes)

**What you need:** a Google account with billing switched on (console.cloud.google.com → *Billing*).

### B1. Create the project and ask for a GPU

1. console.cloud.google.com → top bar → *Select a project* → **New project** → name `dtc-gpu` → *Create*.
   Note the **Project ID** (e.g. `dtc-gpu-123456`).
2. Menu ☰ → *IAM & Admin* → **Quotas** → search `GPUs (all regions)` → *Edit quotas* → ask for **1** → *Submit*.
   Google usually approves within minutes to a day.

### B2. Create the server

1. Menu ☰ → **Compute Engine** → *VM instances* → **Create instance**.
2. Name: `dtc-gpu`. Region: one near you (e.g. `asia-south1` Mumbai), zone e.g. `asia-south1-a`. Note the **zone**.
3. *Machine configuration* → **GPUs** → GPU type **NVIDIA T4**, number **1**. Machine type `n1-standard-8` (8 CPUs, 30 GB).
4. *Boot disk* → *Change* → **Ubuntu 22.04 LTS**, size **100 GB** → *Select*.
5. *Firewall*: tick **Allow HTTP traffic** and **Allow HTTPS traffic**.
6. *Networking* → *Network interfaces* → *External IPv4 address* → **Reserve static external IP address** (so the URL never
   changes) → name `dtc-gpu-ip` → *Reserve*.
7. **Create.** Wait until the green tick shows.

### B3. Install the GPU engine on the server

1. Make your **API key**: any long secret text, e.g. 40 random letters and numbers (a password manager can make one).
   You will paste it in the app later. Keep it secret.
2. In the VM list, click **SSH** next to `dtc-gpu`. A black window opens.
3. Copy the file `gpu_worker/setup_gcp.sh` to the server (in the SSH window: gear icon → *Upload file*), then type
   (one line; put your own values in place of the `<…>`):

   ```
   sudo GITHUB_TOKEN=<token from Part A step 2> REPO=amitkumarshukla1210/DTC_tool_Design API_KEY=<your API key> bash setup_gcp.sh
   ```

4. Wait 10–20 minutes. At the end it prints:

   ```
   GPU server URL:  https://34-12-56-78.sslip.io
   ```

   Note this **URL**. (If the NVIDIA driver was installed, type `sudo reboot` once and wait 2 minutes.)

From now on the server **pulls the latest app code from GitHub every time it starts**, starts the GPU engine by itself,
and uses HTTPS.

### B4. (Optional) Start / Stop from the app – service account

Without this, start and stop the server in the Google Cloud console (VM instances → ▶ Start / ■ Stop).

1. Menu ☰ → *IAM & Admin* → **Service accounts** → *Create service account* → name `dtc-start-stop` → *Create and continue*.
2. Role: **Compute Instance Admin (v1)** → *Continue* → *Done*.
3. Click the new account → **Keys** → *Add key* → *Create new key* → **JSON** → *Create*. A `.json` file downloads.
   Keep it secret (do not email it).

### B5. Connect the app

In the app: **Admin → GPU Settings** →

| Field | What to type |
|---|---|
| Mode | **Google Cloud** |
| GPU server URL | the URL from B3 step 4 (starts with `https://`) |
| API key | your API key from B3 step 1 |
| ID / Password | leave empty (only if your IT adds a login in front of the server) |
| Project ID, Zone, Server name | from B1 and B2 (e.g. `dtc-gpu-123456`, `asia-south1-a`, `dtc-gpu`) |
| Service-account JSON | choose the file from B4 (optional) |

Press **Save**, then **Test connection**. The light shows:

* **grey – Off**: the server is stopped. Press **Start GPU** (needs the service account) or start it in the console.
* **orange – Starting**: wait 2–4 minutes.
* **green – Ready**: jobs go to the GPU.
* **blue – Busy**: a job is running.
* **red – Not reachable**: check the URL and the key.

---

## Using it

1. Open a part → **Output packs** → **Make all outputs**.
2. With the light green, the part is sent to the GPU engine. You see the same progress bar.
3. The result ZIP is saved on your laptop in the **Results folder** (storage folder → `Results` → part code) as
   `<part code>_v1.zip`, then `_v2.zip`, `_v3.zip` … – one new version per run, never overwritten. The list of versions
   is shown under the output packs (made on GPU or laptop, when, how many seconds).
4. If the GPU engine is off, not reachable or the job fails there, **the laptop makes the pack itself** – you always
   get a result.

## Switching off

* It switches itself off (10 minutes after the app was closed, or 30 minutes without a job).
* Or press **Stop GPU** (it waits if a job is running).
* To stop using it: Mode **Off** → **Save**.

## Costs and good practice

* Google Cloud charges only while the server is **running** (plus a small amount for the disk and the static IP).
* Check *Billing → Reports* in the first week. You can set a *Budget alert* there.
* If you think the API key was seen by someone else, make a new one: run step B3 again with the new key and save it in
  the app.
