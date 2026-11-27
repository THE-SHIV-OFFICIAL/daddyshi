"""Admin/Owner commands for the Userbot AutoIndex feature.

/login          - phone number se userbot account login (OTP + 2FA supported)
/setsession     - ready-made Pyrogram string session set karo
/logout         - userbot session hatao
/cancel         - chalu login process cancel karo
/autoindex      - status dekho   |  /autoindex on  |  /autoindex off
/addindex       - /addindex <source_channel> <destination_channel>
/delindex       - /delindex <source_channel>
/listindex      - saare routes dekho
"""
import logging
import re

from pyrogram import Client, filters, enums
from pyrogram.errors import (
    FloodWait,
    PasswordHashInvalid,
    PhoneCodeExpired,
    PhoneCodeInvalid,
    PhoneNumberInvalid,
    SessionPasswordNeeded,
)

from info import API_ID, API_HASH, ADMINS
from util.autoindex import autoindex

logger = logging.getLogger(__name__)

PM_ADMIN = filters.private & filters.user(ADMINS)

# uid -> {"step": "phone"|"code"|"password", "client": Client, "phone": str, "hash": str}
LOGIN_STATE: dict = {}


def _parse_ref(ref: str):
    ref = ref.strip()
    if re.fullmatch(r"-?\d+", ref):
        return int(ref)
    ref = re.sub(r"^(https?://)?(t\.me|telegram\.me)/", "", ref).lstrip("@")
    return ref


async def _safe_delete(message):
    try:
        await message.delete()
    except Exception:
        pass


async def _drop_login(uid: int):
    st = LOGIN_STATE.pop(uid, None)
    if st and st.get("client"):
        try:
            await st["client"].disconnect()
        except Exception:
            pass


# --------------------------------------------------------------------- status
def _status_text() -> str:
    ai = autoindex
    if ai.running and ai.me:
        acc = f"✅ <b>{ai.me.first_name}</b> (<code>{ai.me.id}</code>)"
    else:
        acc = "❌ Login nahi hai (/login ya /setsession use karo)"
    state = "🟢 ON" if ai.enabled else "🔴 OFF"
    lines = [
        "<b>⚡ ᴀᴜᴛᴏ ɪɴᴅᴇx (ᴜsᴇʀʙᴏᴛ)</b>\n",
        f"👤 Userbot : {acc}",
        f"🔁 Status  : {state}",
        f"📦 Routes  : <code>{len(ai.routes)}</code>",
        f"✅ Copied  : <code>{ai.stats['copied']}</code>   ❌ Failed : <code>{ai.stats['failed']}</code>",
        "",
        "<b>Commands</b>",
        "/login - phone se userbot login",
        "/setsession <code>&lt;string&gt;</code> - string session set karo",
        "/logout - userbot session hatao",
        "/addindex <code>&lt;source&gt; &lt;destination&gt;</code>",
        "/delindex <code>&lt;source&gt;</code>",
        "/listindex - saare routes",
        "/autoindex <code>on|off</code>",
    ]
    return "\n".join(lines)


@Client.on_message(filters.command("autoindex") & PM_ADMIN)
async def autoindex_cmd(client, message):
    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ("on", "off"):
            await autoindex.set_enabled(arg == "on")
        else:
            return await message.reply_text("Usage: <code>/autoindex on</code> ya <code>/autoindex off</code>", parse_mode=enums.ParseMode.HTML)
    await message.reply_text(_status_text(), parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)


# ---------------------------------------------------------------------- routes
@Client.on_message(filters.command("addindex") & PM_ADMIN)
async def addindex_cmd(client, message):
    if len(message.command) != 3:
        return await message.reply_text(
            "Usage: <code>/addindex &lt;source_channel&gt; &lt;destination_channel&gt;</code>\n\n"
            "Example: <code>/addindex -1001234567890 -1009876543210</code>\n"
            "(ID ya @username dono chalega)",
            parse_mode=enums.ParseMode.HTML,
        )
    if not autoindex.running:
        return await message.reply_text("❌ Pehle userbot login karo: /login ya /setsession")

    src_ref, dst_ref = _parse_ref(message.command[1]), _parse_ref(message.command[2])
    try:
        src = await autoindex.resolve_chat(src_ref)
    except Exception as e:
        return await message.reply_text(f"❌ Source channel nahi mila: <code>{e}</code>\nUserbot account us channel me hona chahiye.", parse_mode=enums.ParseMode.HTML)
    try:
        dst = await autoindex.resolve_chat(dst_ref)
    except Exception as e:
        return await message.reply_text(f"❌ Destination channel nahi mila: <code>{e}</code>\nUserbot account us channel me hona chahiye.", parse_mode=enums.ParseMode.HTML)

    if src.id == dst.id:
        return await message.reply_text("❌ Source aur destination same nahi ho sakte.")

    await autoindex.add_route(src.id, dst.id)
    await message.reply_text(
        f"✅ <b>Route added</b>\n\n"
        f"📥 Source : <b>{src.title}</b> (<code>{src.id}</code>)\n"
        f"📤 Destination : <b>{dst.title}</b> (<code>{dst.id}</code>)\n\n"
        f"Ab source me aane wali image/video apne aap destination me chali jayegi.",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command("delindex") & PM_ADMIN)
async def delindex_cmd(client, message):
    if len(message.command) != 2:
        return await message.reply_text("Usage: <code>/delindex &lt;source_channel_id&gt;</code>", parse_mode=enums.ParseMode.HTML)
    ref = _parse_ref(message.command[1])
    src_id = ref
    if not isinstance(ref, int):
        if not autoindex.running:
            return await message.reply_text("❌ Username se hatane ke liye userbot login hona chahiye, ya numeric ID do.")
        try:
            src_id = (await autoindex.resolve_chat(ref)).id
        except Exception as e:
            return await message.reply_text(f"❌ Channel nahi mila: <code>{e}</code>", parse_mode=enums.ParseMode.HTML)
    if await autoindex.del_route(src_id):
        await message.reply_text(f"🗑 Route hata diya: <code>{src_id}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text("❌ Is source ka koi route nahi mila.")


@Client.on_message(filters.command("listindex") & PM_ADMIN)
async def listindex_cmd(client, message):
    if not autoindex.routes:
        return await message.reply_text("Koi route nahi hai. /addindex se add karo.")
    lines = ["<b>📦 AutoIndex Routes</b>\n"]
    for i, (s, d) in enumerate(autoindex.routes.items(), 1):
        lines.append(f"{i}. <code>{s}</code> ➜ <code>{d}</code>")
    await message.reply_text("\n".join(lines), parse_mode=enums.ParseMode.HTML)


# ------------------------------------------------------------- session / login
@Client.on_message(filters.command("setsession") & PM_ADMIN)
async def setsession_cmd(client, message):
    if len(message.command) != 2:
        return await message.reply_text("Usage: <code>/setsession &lt;pyrogram_string_session&gt;</code>", parse_mode=enums.ParseMode.HTML)
    session = message.command[1].strip()
    await _safe_delete(message)
    try:
        name = await autoindex.start(session)
    except Exception as e:
        return await client.send_message(message.chat.id, f"❌ Session invalid / login fail: <code>{e}</code>", parse_mode=enums.ParseMode.HTML)
    await client.send_message(
        message.chat.id,
        f"✅ Userbot login ho gaya: <b>{name}</b>\n\nAb /addindex se source ➜ destination set karo.",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command("logout") & PM_ADMIN)
async def logout_cmd(client, message):
    await autoindex.logout()
    await message.reply_text("✅ Userbot logout ho gaya aur saved session hata diya gaya.")


@Client.on_message(filters.command("cancel") & PM_ADMIN)
async def cancel_cmd(client, message):
    if message.from_user.id in LOGIN_STATE:
        await _drop_login(message.from_user.id)
        await message.reply_text("❌ Login cancel kar diya.")


@Client.on_message(filters.command("login") & PM_ADMIN)
async def login_cmd(client, message):
    uid = message.from_user.id
    await _drop_login(uid)
    LOGIN_STATE[uid] = {"step": "phone", "client": None, "phone": None, "hash": None}
    await message.reply_text(
        "📱 <b>Userbot Login</b>\n\n"
        "Apna phone number country code ke sath bhejo.\n"
        "Example: <code>+919876543210</code>\n\n"
        "Cancel karne ke liye /cancel",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(
    PM_ADMIN
    & filters.text
    & ~filters.command(["cancel", "login", "start", "help", "autoindex", "addindex", "delindex", "listindex", "setsession", "logout"]),
    group=-2,
)
async def login_flow(client, message):
    uid = message.from_user.id
    st = LOGIN_STATE.get(uid)
    if not st:
        return
    message.stop_propagation()
    text = message.text.strip()

    try:
        # ---- Step 1: phone number
        if st["step"] == "phone":
            phone = text.replace(" ", "")
            lc = Client(f"login_{uid}", api_id=API_ID, api_hash=API_HASH, in_memory=True)
            await lc.connect()
            try:
                sent = await lc.send_code(phone)
            except Exception:
                await lc.disconnect()
                raise
            st.update(step="code", client=lc, phone=phone, hash=sent.phone_code_hash)
            return await message.reply_text(
                "📨 Telegram ne aapko code bheja hai.\n\n"
                "Code <b>spaces ke sath</b> bhejo, jaise <code>1 2 3 4 5</code>\n"
                "(bina space ke bhejoge to Telegram code block kar sakta hai)",
                parse_mode=enums.ParseMode.HTML,
            )

        lc: Client = st["client"]

        # ---- Step 2: OTP code
        if st["step"] == "code":
            code = re.sub(r"\D", "", text)
            try:
                await lc.sign_in(st["phone"], st["hash"], code)
            except SessionPasswordNeeded:
                st["step"] = "password"
                return await message.reply_text("🔐 2-Step Verification ON hai. Apna password bhejo.")
            return await _finish_login(client, message, uid)

        # ---- Step 3: 2FA password
        if st["step"] == "password":
            await lc.check_password(text)
            await _safe_delete(message)
            return await _finish_login(client, message, uid)

    except PhoneNumberInvalid:
        await _drop_login(uid)
        await message.reply_text("❌ Phone number galat hai. /login se dubara try karo.")
    except PhoneCodeInvalid:
        await message.reply_text("❌ Code galat hai, dubara bhejo (ya /cancel).")
    except PhoneCodeExpired:
        await _drop_login(uid)
        await message.reply_text("❌ Code expire ho gaya. /login se dubara try karo.")
    except PasswordHashInvalid:
        await message.reply_text("❌ Password galat hai, dubara bhejo (ya /cancel).")
    except FloodWait as e:
        await _drop_login(uid)
        await message.reply_text(f"⏳ Telegram flood limit: {e.value} sec baad try karo.")
    except Exception as e:
        logger.exception("login flow error")
        await _drop_login(uid)
        await message.reply_text(f"❌ Login error: <code>{e}</code>", parse_mode=enums.ParseMode.HTML)


async def _finish_login(client, message, uid: int):
    st = LOGIN_STATE.get(uid)
    lc: Client = st["client"]
    session = await lc.export_session_string()
    await _drop_login(uid)
    name = await autoindex.start(session)
    await client.send_message(
        message.chat.id,
        f"✅ <b>Login successful!</b>\n\nUserbot account: <b>{name}</b>\n\n"
        f"Ab /addindex <code>&lt;source&gt; &lt;destination&gt;</code> se channels set karo.",
        parse_mode=enums.ParseMode.HTML,
    )
