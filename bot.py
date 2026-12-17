import os
import json
import time
import asyncio
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
import telebot
from telebot import types
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.functions.channels import JoinChannelRequest, GetFullChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest
from telethon.tl.functions.phone import JoinGroupCallRequest, LeaveGroupCallRequest, CheckGroupCallRequest
from telethon.tl.types import DataJSON
from aiortc import RTCPeerConnection, RTCSessionDescription

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
SUPER_ADMIN = int(os.environ.get("SUPER_ADMIN", "7108313797"))
API_ID = 2040
API_HASH = "b18441a1ff607e10a989891a5462e627"

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="Markdown")
telethon_loop = asyncio.new_event_loop()

def start_loop():
    asyncio.set_event_loop(telethon_loop)
    telethon_loop.run_forever()

threading.Thread(target=start_loop, daemon=True).start()

def run_async(coro):
    return asyncio.run_coroutine_threadsafe(coro, telethon_loop).result(timeout=600)

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")
    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

threading.Thread(target=lambda: HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), HealthHandler).serve_forever(), daemon=True).start()

user_clients = {}
user_calls = {}
user_state = {}

def main_menu():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("🚀 Join Live Now", "🔴 Leave Live")
    kb.row("📊 My Accounts")
    return kb

@bot.message_handler(commands=["start"])
def cmd_start(message):
    if message.from_user.id != SUPER_ADMIN:
        return
    cnt = len(user_clients.get(message.from_user.id, {}))
    bot.reply_to(message, f"🎧 *Silent Listener Bot (muted=True)*\n\n✅ লোড করা অ্যাকাউন্ট: *{cnt} টি*\n📂 `.json` ব্যাকআপ ফাইল ফরওয়ার্ড করুন অথবা নিচের বাটন চাপুন:", reply_markup=main_menu())

@bot.message_handler(content_types=["document"])
def handle_json(message):
    if message.from_user.id != SUPER_ADMIN:
        return
    if not message.document.file_name.endswith(".json"):
        return
    wait = bot.reply_to(message, "⏳ `.json` ফাইল থেকে সেশন লোড হচ্ছে...")
    file_info = bot.get_file(message.document.file_id)
    raw = bot.download_file(file_info.file_path)
    data = json.loads(raw.decode("utf-8"))
    sessions = data if isinstance(data, dict) else data.get("sessions", {})

    async def load_all():
        uid = message.from_user.id
        user_clients[uid] = {}
        loaded = 0
        for phone, s_str in sessions.items():
            try:
                cl = TelegramClient(StringSession(s_str), API_ID, API_HASH)
                await cl.connect()
                if await cl.is_user_authorized():
                    user_clients[uid][phone] = cl
                    loaded += 1
            except Exception:
                pass
        return loaded

    total = run_async(load_all())
    bot.edit_message_text(f"✅ সফলভাবে *{total} টি* অ্যাকাউন্ট লোড হয়েছে!", wait.chat.id, wait.message_id)

@bot.message_handler(func=lambda m: m.text == "📊 My Accounts")
def my_accs(message):
    if message.from_user.id != SUPER_ADMIN:
        return
    cnt = len(user_clients.get(message.from_user.id, {}))
    bot.reply_to(message, f"📊 বর্তমানে লোড আছে: *{cnt} টি অ্যাকাউন্ট*")

@bot.message_handler(func=lambda m: m.text == "🔴 Leave Live")
def leave_live(message):
    if message.from_user.id != SUPER_ADMIN:
        return
    uid = message.from_user.id
    calls = user_calls.get(uid, [])
    if not calls:
        bot.reply_to(message, "ℹ️ কোনো লাইভ সক্রিয় নেই।")
        return

    async def do_leave():
        for cl, c_obj, pc, task in calls:
            try:
                task.cancel()
            except Exception:
                pass
            try:
                await pc.close()
            except Exception:
                pass
            try:
                await cl(LeaveGroupCallRequest(call=c_obj, source=0))
            except Exception:
                pass
        user_calls[uid] = []

    run_async(do_leave())
    bot.reply_to(message, "🔴 সব অ্যাকাউন্ট লাইভ থেকে বের হয়ে গেছে।")

@bot.message_handler(func=lambda m: m.text == "🚀 Join Live Now")
def ask_link(message):
    if message.from_user.id != SUPER_ADMIN:
        return
    uid = message.from_user.id
    if not user_clients.get(uid):
        bot.reply_to(message, "⚠️ আগে `.json` ফাইল দিন!")
        return
    user_state[uid] = {"step": "link"}
    bot.reply_to(message, "🔗 গ্রুপ বা চ্যানেলের লিংক দিন:")

@bot.message_handler(func=lambda m: m.from_user.id in user_state)
def handle_steps(message):
    uid = message.from_user.id
    st = user_state[uid]
    if st["step"] == "link":
        st["link"] = message.text.strip()
        st["step"] = "count"
        total = len(user_clients.get(uid, {}))
        bot.reply_to(message, f"👥 কয়টি আইডি জয়েন করবে সংখ্যা লিখুন (আছে *{total} টি*):")
    elif st["step"] == "count":
        try:
            cnt = int(message.text.strip())
        except Exception:
            bot.reply_to(message, "❌ সঠিক সংখ্যা লিখুন।")
            return
        link = st["link"]
        del user_state[uid]
        wait_msg = bot.reply_to(message, f"⏳ *{cnt} টি অ্যাকাউন্ট* নিয়ে `{link}`-এ Silent Listener (`muted=True`) মোডে জয়েন হচ্ছে...")

        async def join_webrtc_listeners():
            selected = list(user_clients.get(uid, {}).items())[:cnt]
            user_calls[uid] = []
            first_client = selected[0][1]
            if not first_client.is_connected():
                await first_client.connect()

            try:
                if "+" in link or "joinchat/" in link:
                    inv = link.split("+")[-1].split("joinchat/")[-1].replace("/", "")
                    await first_client(ImportChatInviteRequest(inv))
                else:
                    await first_client(JoinChannelRequest(link))
            except Exception:
                pass

            try:
                entity = await first_client.get_entity(link)
                full = await first_client(GetFullChannelRequest(channel=entity))
                c_obj = full.full_chat.call
                if not c_obj:
                    return -1, "লাইভ চালু নেই"
            except Exception as e:
                return 0, str(e)

            success = 0
            last_err = ""
            for lbl, client in selected:
                try:
                    try:
                        if not client.is_connected():
                            await client.connect()


                        if "+" in link or "joinchat/" in link:
                            inv = link.split("+")[-1].split("joinchat/")[-1].replace("/", "")
                            await client(ImportChatInviteRequest(inv))
                        else:
                            await client(JoinChannelRequest(link))
                    except Exception:
                        pass
                    ent = await client.get_entity(link)
                    f_chat = await client(GetFullChannelRequest(channel=ent))
                    my_call = f_chat.full_chat.call
                    if not my_call:
                        continue

                    me = await client.get_input_entity("me")
                    pc = RTCPeerConnection()
                    pc.addTransceiver("audio", direction="recvonly")
                    offer = await pc.createOffer()
                    await pc.setLocalDescription(offer)

                    sdp_lines = offer.sdp.splitlines()
                    ufrag = next((l.split(":")[1] for l in sdp_lines if l.startswith("a=ice-ufrag:")), "ufrag1")
                    pwd = next((l.split(":")[1] for l in sdp_lines if l.startswith("a=ice-pwd:")), "pwd1234567890123456789012")
                    fp = next((l.split(" ")[1] for l in sdp_lines if l.startswith("a=fingerprint:")), "")
                    ssrc = int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF

                    tg_params = json.dumps({
                        "ufrag": ufrag,
                        "pwd": pwd,
                        "fingerprints": [{"hash": "sha-256", "setup": "actpass", "fingerprint": fp}],
                        "ssrc": ssrc,
                        "ssrc-groups": []
                    })

                    res_call = await client(JoinGroupCallRequest(
                        call=my_call,
                        join_as=me,
                        params=DataJSON(data=tg_params),
                        muted=True,
                        video_stopped=True
                    ))

                    for upd in getattr(res_call, "updates", []):
                        if hasattr(upd, "params") and hasattr(upd.params, "data"):
                            ans = json.loads(upd.params.data)
                            if "transport" in ans:
                                tr = ans["transport"]
                                cands = "\r\n".join(
                                    f"a=candidate:{c['foundation']} {c['component']} {c['protocol']} {c['priority']} {c['ip']} {c['port']} typ {c['type']}"
                                    for c in tr.get("candidates", [])
                                )
                                ans_sdp = (
                                    f"v=0\r\no=- 0 0 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\n"
                                    f"m=audio 9 UDP/TLS/RTP/SAVPF 111\r\nc=IN IP4 0.0.0.0\r\n"
                                    f"a=ice-ufrag:{tr.get('ufrag','')}\r\na=ice-pwd:{tr.get('pwd','')}\r\n"
                                    f"a=fingerprint:sha-256 {tr.get('fingerprints',[{}])[0].get('fingerprint','')}\r\n"
                                    f"a=setup:passive\r\na=mid:0\r\na=rtcp-mux\r\na=sendonly\r\na=rtpmap:111 opus/48000/2\r\n{cands}\r\n"

                                )
                                await pc.setRemoteDescription(RTCSessionDescription(sdp=ans_sdp, type="answer"))

                    async def keep_alive(cl, call_ref, s_id):
                        while True:
                            await asyncio.sleep(20)
                            try:
                                await cl(CheckGroupCallRequest(call=call_ref, sources=[s_id]))
                            except Exception:
                                break

                    task = asyncio.create_task(keep_alive(client, c_obj, ssrc))
                    user_calls[uid].append((client, c_obj, pc, task))
                    success += 1
                    await asyncio.sleep(0.7)
                except Exception as e:
                    last_err = str(e)
            return success, last_err

        res, err = run_async(join_webrtc_listeners())
        if res == -1:
            bot.edit_message_text("❌ এই গ্রুপ/চ্যানেলে কোনো লাইভ চালু নেই!", wait_msg.chat.id, wait_msg.message_id)
        elif res == 0:
            bot.edit_message_text(f"⚠️ একটি আইডিও ঢুকতে পারেনি!\nকারণ: `{err}`", wait_msg.chat.id, wait_msg.message_id)
        else:
            bot.edit_message_text(f"✅ *Silent Listener জয়েন সম্পন্ন!*\n🎧 মিউট অবস্থায় (`muted=True`) লাইভে আছে: *{res} টি অ্যাকাউন্ট*", wait_msg.chat.id, wait_msg.message_id)

while True:
    try:
        bot.remove_webhook()
        bot.infinity_polling(skip_pending=True, timeout=60, long_polling_timeout=60)
    except Exception:
        time.sleep(5)
