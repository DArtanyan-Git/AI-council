# Mobile PWA, Tunnels & Telegram Bot

AI Council lets you run and monitor your council from your phone while your PC is awake. When remote access is active, closing the desktop window minimizes AI Council to the system tray and keeps the PC awake with an automatic idle timeout.

## 1. Mobile PWA (Full UI on Phone)

1. Open **Settings → Phone & Telegram**.
2. Choose your transport:
   - **Cloudflare Quick (`*.trycloudflare.com`)** — zero domain setup via `cloudflared`.
   - **Cloudflare Custom Domain** — permanent HTTPS domain using a tunnel token stored in your OS keyring.
   - **Tailscale (`*.ts.net`)** — direct private mesh access with zero third-party proxy.
3. Click **Show QR Code** and scan from your phone. The one-time pairing token exchanges for an `HttpOnly; SameSite=Strict` session cookie.
4. Tap **Add to Home Screen** on iOS or Android to install the PWA.

## 2. Telegram Bot (No Domain or Tunnel Needed)

1. Create a bot with `@BotFather` and paste the token in **Settings → Phone & Telegram** (stored only in your OS keyring).
2. Start the bot and send `/start` from your phone.
3. Confirm the 6-digit pairing request directly on your **PC screen** (*Approve this device*).
4. By default, the bot runs in **Privacy-First (`notifications_only`)** mode: it sends round status alerts and inline control buttons without transmitting source code or message contents. Full mode (text & `.ogg` voice messages via Whisper) is opt-in with explicit confirmation.

## Revoking Devices

Revoke any individual phone/Telegram session or click **Revoke All Devices** at any time in **Settings → Phone & Telegram**.
