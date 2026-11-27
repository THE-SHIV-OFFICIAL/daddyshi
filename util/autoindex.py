"""Userbot AutoIndex engine.

Owner/admin ke Pyrogram user-session se login karke, source channel(s) me aane wali
image/video ko automatically destination channel me copy kar deta hai.

Config MongoDB me `admin_database.autoindex` collection (doc _id="cfg") me save hota hai:
    {
        "session":  "<pyrogram string session>",
        "enabled":  True,
        "routes":   {"-100111": -100222, ...}      # source -> destination
    }
"""
import asyncio
import logging
import os
import time
from typing import Dict, Optional

from pyrogram import Client, filters
from pyrogram.errors import (
    ChatForwardsRestricted,
    FloodWait,
    PeerIdInvalid,
)
from pyrogram.handlers import MessageHandler
from pyrogram.types import Message

from database.config_db import mdb
from info import API_ID, API_HASH, SLEEP_THRESHOLD

logger = logging.getLogger("autoindex")

_col = mdb.db["autoindex"]
_CFG_ID = "cfg"

# Env se bhi session diya ja sakta hai (DB wala session isse priority me hai)
ENV_SESSION = os.environ.get("USERBOT_SESSION", "").strip()


class AutoIndex:
    def __init__(self) -> None:
        self.app: Optional[Client] = None
        self.enabled: bool = True
        self.routes: Dict[int, int] = {}          # source_id -> destination_id
        self.me = None                            # userbot account info
        self._queue: "asyncio.Queue[tuple]" = asyncio.Queue()
        self._worker: Optional[asyncio.Task] = None
        self._seen_groups: Dict[tuple, float] = {}  # (chat_id, media_group_id) -> ts
        self.stats = {"copied": 0, "failed": 0}

    # ------------------------------------------------------------------ config
    async def _load(self) -> dict:
        doc = await _col.find_one({"_id": _CFG_ID}) or {}
        self.enabled = doc.get("enabled", True)
        self.routes = {int(k): int(v) for k, v in (doc.get("routes") or {}).items()}
        return doc

    async def _save(self, **fields) -> None:
        await _col.update_one({"_id": _CFG_ID}, {"$set": fields}, upsert=True)

    async def get_session(self) -> str:
        doc = await _col.find_one({"_id": _CFG_ID}) or {}
        return doc.get("session") or ENV_SESSION

    # ------------------------------------------------------------- lifecycle
    @property
    def running(self) -> bool:
        return bool(self.app and self.app.is_connected)

    async def start_saved(self) -> None:
        """Bot start hone par saved session se userbot chalu karo (agar hai)."""
        await self._load()
        session = await self.get_session()
        if not session:
            logger.info("AutoIndex: koi userbot session saved nahi hai (skip).")
            return
        try:
            await self.start(session, persist=False)
        except Exception as e:
            logger.error(f"AutoIndex: userbot start failed: {e}")

    async def start(self, session: str, persist: bool = True) -> str:
        """Userbot start karo. Account ka naam return karta hai."""
        await self.stop()
        await self._load()

        app = Client(
            name="autoindex_userbot",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session,
            sleep_threshold=SLEEP_THRESHOLD,
            in_memory=True,
        )
        app.add_handler(MessageHandler(self._on_message, filters.create(self._media_filter)))
        await app.start()
        self.app = app
        self.me = await app.get_me()

        if persist:
            await self._save(session=session)

        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run_worker())
        asyncio.create_task(self.warm_peers())
        logger.info(f"AutoIndex: userbot started as {self.me.first_name} ({self.me.id})")
        return self.me.first_name or str(self.me.id)

    async def stop(self) -> None:
        if self.app:
            try:
                await self.app.stop()
            except Exception as e:
                logger.debug(f"AutoIndex stop ignored: {e}")
        self.app = None
        self.me = None

    async def logout(self) -> None:
        await self.stop()
        await _col.update_one({"_id": _CFG_ID}, {"$unset": {"session": ""}}, upsert=True)

    async def warm_peers(self) -> None:
        """In-memory session me peers cache nahi hote; dialogs fetch karke cache bharo."""
        if not self.app:
            return
        try:
            async for _ in self.app.get_dialogs():
                pass
        except Exception as e:
            logger.debug(f"AutoIndex warm_peers: {e}")

    # ---------------------------------------------------------------- routes
    async def set_enabled(self, value: bool) -> None:
        self.enabled = value
        await self._save(enabled=value)

    async def add_route(self, source: int, dest: int) -> None:
        self.routes[source] = dest
        await self._save(routes={str(k): v for k, v in self.routes.items()})

    async def del_route(self, source: int) -> bool:
        if source not in self.routes:
            return False
        self.routes.pop(source)
        await self._save(routes={str(k): v for k, v in self.routes.items()})
        return True

    async def resolve_chat(self, ref):
        """Userbot ke through chat resolve karo (id ya @username)."""
        if not self.app:
            raise RuntimeError("Userbot login nahi hai")
        try:
            return await self.app.get_chat(ref)
        except (PeerIdInvalid, KeyError, ValueError):
            await self.warm_peers()
            return await self.app.get_chat(ref)

    # ---------------------------------------------------------------- filter
    @staticmethod
    def _is_wanted_media(m: Message) -> bool:
        if m.photo or m.video or m.animation:
            return True
        doc = m.document
        if doc and doc.mime_type and doc.mime_type.startswith(("video/", "image/")):
            return True
        return False

    async def _media_filter(self, _, m: Message) -> bool:
        if not self.enabled or not m.chat or m.chat.id not in self.routes:
            return False
        return self._is_wanted_media(m)

    # --------------------------------------------------------------- handler
    async def _on_message(self, _, m: Message) -> None:
        dest = self.routes.get(m.chat.id)
        if dest is None:
            return

        if m.media_group_id:
            key = (m.chat.id, m.media_group_id)
            now = time.time()
            # purane entries saaf karo
            for k in [k for k, t in self._seen_groups.items() if now - t > 300]:
                self._seen_groups.pop(k, None)
            if key in self._seen_groups:
                return  # album pehle hi queue ho chuka hai
            self._seen_groups[key] = now
            await self._queue.put((m.chat.id, m.id, dest, True))
        else:
            await self._queue.put((m.chat.id, m.id, dest, False))

    # ---------------------------------------------------------------- worker
    async def _run_worker(self) -> None:
        while True:
            src, msg_id, dest, is_group = await self._queue.get()
            try:
                if is_group:
                    await asyncio.sleep(2)  # album ke saare parts aane do
                await self._transfer(src, msg_id, dest, is_group)
                self.stats["copied"] += 1
            except Exception as e:
                self.stats["failed"] += 1
                logger.error(f"AutoIndex transfer failed ({src}/{msg_id} -> {dest}): {e}")
            await asyncio.sleep(1)  # flood se bachne ke liye halka gap

    async def _transfer(self, src: int, msg_id: int, dest: int, is_group: bool) -> None:
        app = self.app
        if not app:
            raise RuntimeError("userbot stopped")

        for _attempt in range(3):
            try:
                if is_group:
                    await app.copy_media_group(dest, src, msg_id)
                else:
                    await app.copy_message(dest, src, msg_id)
                return
            except FloodWait as e:
                await asyncio.sleep(e.value + 1)
            except ChatForwardsRestricted:
                # Source channel "restrict saving content" hai -> download + re-upload
                await self._reupload(src, msg_id, dest, is_group)
                return
        raise RuntimeError("FloodWait retries exhausted")

    async def _reupload(self, src: int, msg_id: int, dest: int, is_group: bool) -> None:
        app = self.app
        if is_group:
            msgs = await app.get_media_group(src, msg_id)
        else:
            msgs = [await app.get_messages(src, msg_id)]
        for msg in msgs:
            if not self._is_wanted_media(msg):
                continue
            path = await app.download_media(msg)
            if not path:
                continue
            try:
                caption = msg.caption.html if msg.caption else None
                if msg.photo:
                    await app.send_photo(dest, path, caption=caption)
                elif msg.video:
                    await app.send_video(
                        dest, path, caption=caption,
                        duration=msg.video.duration, width=msg.video.width,
                        height=msg.video.height, supports_streaming=True,
                    )
                elif msg.animation:
                    await app.send_animation(dest, path, caption=caption)
                else:
                    await app.send_document(dest, path, caption=caption)
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass


autoindex = AutoIndex()
