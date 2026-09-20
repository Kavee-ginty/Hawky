const express = require('express');
const cors = require('cors');
const qrcode = require('qrcode');
const axios = require('axios');
const path = require('path');
const fs = require('fs');
const pino = require('pino');
const {
    default: makeWASocket,
    useMultiFileAuthState,
    DisconnectReason,
    fetchLatestBaileysVersion
} = require('@whiskeysockets/baileys');

const app = express();
app.use(cors());
app.use(express.json());

const PORT = 3000;
const AGENT_WEBHOOK_URL = process.env.AGENT_WEBHOOK_URL || 'http://localhost:8000/webhook';

let sock = null;
let currentQR = null;
let currentQRImage = null;
let connectionState = 'STARTING'; // STARTING, SCAN_QR_CODE, WORKING, DISCONNECTED

const authFolder = path.join(__dirname, 'auth_info_baileys');
if (!fs.existsSync(authFolder)) {
    fs.mkdirSync(authFolder, { recursive: true });
}

async function startWhatsApp() {
    connectionState = 'STARTING';
    const { state, saveCreds } = await useMultiFileAuthState(authFolder);
    const { version } = await fetchLatestBaileysVersion();

    sock = makeWASocket({
        version,
        logger: pino({ level: 'silent' }),
        printQRInTerminal: true,
        auth: state,
        browser: ['Hawky PM Agent', 'Chrome', '1.0.0']
    });

    sock.ev.on('creds.update', saveCreds);

    sock.ev.on('connection.update', async (update) => {
        const { connection, lastDisconnect, qr } = update;

        if (qr) {
            currentQR = qr;
            connectionState = 'SCAN_QR_CODE';
            try {
                currentQRImage = await qrcode.toDataURL(qr);
                console.log('\n======================================================');
                console.log('📌 SCAN QR CODE VIA BROWSER AT: http://localhost:3000');
                console.log('======================================================\n');
            } catch (err) {
                console.error('Error generating QR image:', err);
            }
        }

        if (connection === 'close') {
            const statusCode = lastDisconnect?.error?.output?.statusCode;
            const shouldReconnect = statusCode !== DisconnectReason.loggedOut;
            connectionState = 'DISCONNECTED';
            console.log(`Connection closed (reason: ${statusCode}). Reconnecting: ${shouldReconnect}`);
            if (shouldReconnect) {
                setTimeout(startWhatsApp, 3000);
            }
        } else if (connection === 'open') {
            connectionState = 'WORKING';
            currentQR = null;
            currentQRImage = null;
            console.log('\n✅ WhatsApp Connected Successfully! Hawky Agent is Online.');
        }
    });

function getActualMessage(message) {
    if (!message) return null;
    if (message.ephemeralMessage?.message) return getActualMessage(message.ephemeralMessage.message);
    if (message.viewOnceMessage?.message) return getActualMessage(message.viewOnceMessage.message);
    if (message.viewOnceMessageV2?.message) return getActualMessage(message.viewOnceMessageV2.message);
    if (message.viewOnceMessageV2Extension?.message) return getActualMessage(message.viewOnceMessageV2Extension.message);
    if (message.documentWithCaptionMessage?.message) return getActualMessage(message.documentWithCaptionMessage.message);
    return message;
}

const bridgeStartTime = Math.floor(Date.now() / 1000);

    // Handle Incoming Messages & Forward to Agent Webhook
    sock.ev.on('messages.upsert', async ({ messages, type }) => {
        for (const msg of messages) {
            if (!msg.message) continue;

            const actualMsg = getActualMessage(msg.message);
            if (!actualMsg) continue;

            const messageId = msg.key.id;
            const from = msg.key.remoteJid;
            const fromMe = msg.key.fromMe;
            const participant = msg.key.participant || msg.participant || from;
            const pushName = msg.pushName || (fromMe ? 'Me' : 'User');

            // 1. Skip Stickers completely (Do not process or reply to stickers)
            const isSticker = Boolean(actualMsg.stickerMessage);
            if (isSticker) {
                console.log(`⏩ [Skipping Sticker Message] ID: ${messageId} from ${pushName} (${from})`);
                continue;
            }

            // 2. Skip Reactions, Polls, and Protocol system messages
            const isReaction = Boolean(actualMsg.reactionMessage);
            const isPoll = Boolean(
                actualMsg.pollCreationMessage ||
                actualMsg.pollCreationMessageV2 ||
                actualMsg.pollCreationMessageV3 ||
                actualMsg.pollUpdateMessage
            );
            const isProtocol = Boolean(actualMsg.protocolMessage);

            if (isReaction || isPoll || isProtocol) {
                console.log(`⏩ [Skipping Non-Actionable Event] ID: ${messageId} | Type: ${isReaction ? 'reaction' : isPoll ? 'poll' : 'protocol'}`);
                continue;
            }

            // Extract timestamp & filter out historical messages synced on startup/reconnection
            const rawTimestamp = msg.messageTimestamp;
            const msgTimestamp = typeof rawTimestamp === 'number'
                ? rawTimestamp
                : (rawTimestamp && typeof rawTimestamp.low === 'number' ? rawTimestamp.low : Number(rawTimestamp || 0));

            if (msgTimestamp && msgTimestamp < bridgeStartTime - 10) {
                console.log(`⏩ [Skipping Historic Message] ID: ${messageId} | Timestamp: ${msgTimestamp} < Bridge Start: ${bridgeStartTime}`);
                continue;
            }

            // Extract text body
            const body =
                actualMsg.conversation ||
                actualMsg.extendedTextMessage?.text ||
                actualMsg.imageMessage?.caption ||
                actualMsg.documentMessage?.caption ||
                '';

            // Extract context info across message types
            const contextInfo =
                actualMsg.extendedTextMessage?.contextInfo ||
                actualMsg.imageMessage?.contextInfo ||
                actualMsg.documentMessage?.contextInfo ||
                actualMsg.videoMessage?.contextInfo ||
                {};

            // Extract mentioned JIDs
            const mentionedJidList = contextInfo.mentionedJid || [];

            // Extract quoted message
            const quotedMsg = contextInfo.quotedMessage;
            const quotedParticipant = contextInfo.participant;

            const hasMedia = Boolean(actualMsg.imageMessage || actualMsg.documentMessage);

            console.log(`\n📩 [WhatsApp Event] From: ${pushName} (${from}) | Text: "${body}" | Mentions: [${mentionedJidList.join(', ')}]`);

            const payload = {
                event: 'message',
                botLid: sock?.user?.lid || 'REDACTED',
                botJid: sock?.user?.id || 'REDACTED:2@s.whatsapp.net',
                data: {
                    id: messageId,
                    timestamp: msgTimestamp || Math.floor(Date.now() / 1000),
                    from: from,
                    fromMe: fromMe,
                    body: body,
                    mentionedJidList: mentionedJidList,
                    chatId: from,
                    author: participant,
                    hasMedia: hasMedia,
                    _data: {
                        notifyName: pushName,
                        quotedParticipant: quotedParticipant
                    }
                }
            };

            // Post to Python FastAPI Agent Webhook
            try {
                const resp = await axios.post(AGENT_WEBHOOK_URL, payload, { timeout: 10000 });
                console.log(`   -> Forwarded to Agent backend: ${resp.status}`);
            } catch (err) {
                console.error(`   -> Error forwarding to Agent webhook:`, err.message);
            }
        }
    });
}

// REST API Endpoints (WAHA-compatible)

// 1. Send Text
app.post('/api/sendText', async (req, res) => {
    try {
        const { chatId, text } = req.body;
        if (!sock || connectionState !== 'WORKING') {
            return res.status(503).json({ error: 'WhatsApp not connected' });
        }
        await sock.sendMessage(chatId, { text });
        res.json({ success: true });
    } catch (err) {
        console.error('Error sending text:', err);
        res.status(500).json({ error: err.message });
    }
});

// 2. Typing indicators
app.post('/api/startTyping', async (req, res) => {
    try {
        const { chatId } = req.body;
        if (sock && connectionState === 'WORKING') {
            await sock.sendPresenceUpdate('composing', chatId);
        }
        res.json({ success: true });
    } catch (err) {
        res.json({ success: false });
    }
});

app.post('/api/stopTyping', async (req, res) => {
    try {
        const { chatId } = req.body;
        if (sock && connectionState === 'WORKING') {
            await sock.sendPresenceUpdate('paused', chatId);
        }
        res.json({ success: true });
    } catch (err) {
        res.json({ success: false });
    }
});

// 3. Send File / Document
app.post('/api/sendFile', async (req, res) => {
    try {
        const { chatId, file, caption } = req.body;
        if (!sock || connectionState !== 'WORKING') {
            return res.status(503).json({ error: 'WhatsApp not connected' });
        }
        await sock.sendMessage(chatId, {
            document: { url: file.url },
            fileName: file.filename || 'attachment',
            caption: caption || ''
        });
        res.json({ success: true });
    } catch (err) {
        console.error('Error sending file:', err);
        res.status(500).json({ error: err.message });
    }
});

// 4. Session status
app.get('/api/sessions/:session', (req, res) => {
    res.json({
        status: connectionState,
        me: sock?.user || null
    });
});

// 5. Interactive QR Code Web Dashboard
app.get('/', (req, res) => {
    if (connectionState === 'WORKING') {
        return res.send(`
            <!DOCTYPE html>
            <html>
            <head>
                <title>Hawky WhatsApp Agent - Connected</title>
                <meta name="viewport" content="width=device-width, initial-scale=1">
                <style>
                    body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f172a; color: #f8fafc; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
                    .card { background: #1e293b; padding: 2.5rem; border-radius: 1rem; box-shadow: 0 20px 25px -5px rgba(0,0,0,0.5); text-align: center; max-width: 420px; width: 90%; }
                    .badge { background: #10b981; color: #fff; padding: 0.4rem 1rem; border-radius: 9999px; font-weight: bold; display: inline-block; margin-bottom: 1.5rem; }
                    h1 { margin-top: 0; font-size: 1.5rem; }
                    p { color: #94a3b8; font-size: 0.95rem; line-height: 1.5; }
                </style>
            </head>
            <body>
                <div class="card">
                    <div class="badge">🟢 ONLINE & CONNECTED</div>
                    <h1>🦅 Hawky WhatsApp Agent</h1>
                    <p>Your WhatsApp number is connected and actively listening for group mentions.</p>
                    <p>Tag <b>@REDACTED</b> in your project planning group to start managing tasks!</p>
                </div>
            </body>
            </html>
        `);
    }

    if (!currentQRImage) {
        return res.send(`
            <!DOCTYPE html>
            <html>
            <head>
                <title>Hawky - Generating QR...</title>
                <meta http-equiv="refresh" content="2">
                <style>
                    body { font-family: sans-serif; background: #0f172a; color: #fff; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
                </style>
            </head>
            <body>
                <p>⏳ Starting WhatsApp bridge & generating QR code... (auto-refreshing)</p>
            </body>
            </html>
        `);
    }

    res.send(`
        <!DOCTYPE html>
        <html>
        <head>
            <title>Scan WhatsApp QR - Hawky Agent</title>
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <meta http-equiv="refresh" content="15">
            <style>
                body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f172a; color: #f8fafc; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; }
                .card { background: #1e293b; padding: 2.5rem; border-radius: 1.25rem; box-shadow: 0 20px 25px -5px rgba(0,0,0,0.5); text-align: center; max-width: 440px; width: 90%; }
                .qr-container { background: #ffffff; padding: 1.2rem; border-radius: 1rem; display: inline-block; margin: 1.5rem 0; }
                .qr-container img { width: 260px; height: 260px; display: block; }
                h1 { margin-top: 0; font-size: 1.4rem; color: #38bdf8; }
                ol { text-align: left; color: #cbd5e1; font-size: 0.9rem; line-height: 1.6; padding-left: 1.4rem; }
                .footer { font-size: 0.8rem; color: #64748b; margin-top: 1rem; }
            </style>
        </head>
        <body>
            <div class="card">
                <h1>📱 Connect WhatsApp Number</h1>
                <div class="qr-container">
                    <img src="${currentQRImage}" alt="Scan WhatsApp QR" />
                </div>
                <ol>
                    <li>Open <b>WhatsApp</b> on your phone (+REDACTED)</li>
                    <li>Tap <b>Settings / Menu (⋮)</b> &rarr; <b>Linked Devices</b></li>
                    <li>Tap <b>Link a Device</b> and scan this QR code</li>
                </ol>
                <div class="footer">Page auto-refreshes every 15 seconds.</div>
            </div>
        </body>
        </html>
    `);
});

app.get('/qr', (req, res) => {
    res.redirect('/');
});

app.listen(PORT, () => {
    console.log(`\n🚀 WhatsApp Bridge running on http://localhost:${PORT}`);
    startWhatsApp();
});
