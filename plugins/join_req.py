import logging
from pyrogram import Client, filters
from pyrogram.types import ChatJoinRequest
from database.users_chats_db import db
from info import ADMINS, REQUEST_FSUB_CHATS

logger = logging.getLogger(__name__)


# Records join requests for "request" must-join chats. The bot NEVER approves them;
# a pending request is enough for the user to get movies.
@Client.on_chat_join_request(filters.chat(REQUEST_FSUB_CHATS) if REQUEST_FSUB_CHATS else filters.chat([]))
async def join_reqs(client, request: ChatJoinRequest):
    user = request.from_user
    await db.add_join_req(user.id, request.chat.id)
    logger.info(f"Join request recorded: user {user.id} in chat {request.chat.id} (not approved)")


@Client.on_message(filters.command("delreq") & filters.private & filters.user(ADMINS))
async def del_requests(client, message):
    await db.del_join_req()
    await message.reply("<b>⚙ ꜱᴜᴄᴄᴇꜱꜱғᴜʟʟʏ ᴀʟʟ ᴊᴏɪɴ ʀᴇǫᴜᴇꜱᴛꜱ ᴅᴇʟᴇᴛᴇᴅ</b>")
