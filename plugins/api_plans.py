"""
Movie API key shop (replaces the old "Earn Money" feature).

User flow   : /buyapi (or the "Buy API Key" button) -> choose plan -> pay via UPI gateway ->
              key is delivered in PM automatically -> sale is posted in the sales logger channel.
Owner power : /giveapi, /revokeapi, /apiinfo, /apiusers, /apisales, /syncapi
"""
import asyncio
import html
import logging
from datetime import timedelta

import pytz
from pyrogram import Client, filters, enums
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.api_db import api_db, utcnow
from database.ia_filterdb import Media, Media2
from info import (API_OWNERS, API_PLANS, API_PUBLIC_URL, OWNERID, PAYMENT_API_KEY, PAYMENT_BASE_URL,
                  PAYMENT_CUSTOMER_EMAIL, PAYMENT_ORDER_TTL, SALES_BOT_USERNAME, SALES_BUTTON_TEXT,
                  SALES_FOOTER, SALES_LOG_CHANNEL)
from util.payment_gateway import PaymentError, create_payment, get_payment_status
from utils import temp

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')
HTML = enums.ParseMode.HTML
OWNER_FILTER = filters.user(API_OWNERS)


# ----------------------------------------------------------------- helpers
def ist(dt):
    return pytz.utc.localize(dt).astimezone(IST).strftime('%d %b %Y, %I:%M %p IST') if dt else '—'


def esc(v):
    return html.escape(str(v if v is not None else ''))


def money(v):
    v = float(v)
    return f'{v:.2f}'.rstrip('0').rstrip('.')


def site_url():
    return f'{API_PUBLIC_URL}site'


def plan_line(key):
    p = API_PLANS[key]
    return (f"{p['emoji']} <b>{p['name']}</b> — ₹{p['price']} / {p['months']} months\n"
            f"     ├ {p['daily_limit']:,} requests per day\n"
            f"     └ search + movie list (name, year, id) + play/stream link")


def plans_text():
    return ("<b>🔑 MOVIE API KEY</b>\n\n"
            "Hamare movie database ko apni <b>website, bot ya app</b> mein use karo. Har movie ka "
            "<b>name, year aur id</b> API se milta hai, aur website mein movie seedha <b>play</b> bhi ho jaati hai.\n\n"
            f"{plan_line('beta')}\n\n{plan_line('business')}\n\n"
            "💳 Payment UPI se hota hai (GPay / PhonePe / Paytm / FamPay). Payment hote hi "
            "<b>key apne aap yahin PM mein aa jaati hai</b>.\n"
            f"🌐 Docs + live demo player: {site_url()}")


def plans_markup():
    rows = [[InlineKeyboardButton(f"{API_PLANS[k]['emoji']} {API_PLANS[k]['name']} — ₹{API_PLANS[k]['price']} / "
                                  f"{API_PLANS[k]['months']} months", callback_data=f'apiplan#{k}')]
            for k in API_PLANS]
    rows.append([InlineKeyboardButton('🔑 My API Key', callback_data='apimykey'),
                 InlineKeyboardButton('🌐 Docs & Player', url=site_url())])
    rows.append([InlineKeyboardButton('⇋ ʙᴀᴄᴋ ᴛᴏ ʜᴏᴍᴇ ⇋', callback_data='start')])
    return InlineKeyboardMarkup(rows)


async def send_plans(client, message):
    return await message.reply_text(plans_text(), reply_markup=plans_markup(), parse_mode=HTML,
                                    disable_web_page_preview=True)


def abs_url(u):
    if not u:
        return None
    return u if u.startswith('http') else f"{PAYMENT_BASE_URL}/{u.lstrip('/')}"


async def safe_send(client, chat_id, text, **kw):
    try:
        return await client.send_message(chat_id, text, parse_mode=HTML, disable_web_page_preview=True, **kw)
    except Exception as e:
        logger.warning('send_message to %s failed: %s', chat_id, e)
        return None


def key_card(raw, doc, renewal):
    p = API_PLANS[doc['plan']]
    head = '✅ <b>Payment received — plan renewed!</b>' if renewal else '✅ <b>Payment received — API key ready!</b>'
    key_part = ('\n🔑 Aapki purani key hi chalti rahegi (validity badh gayi).\n' if renewal else
                f'\n🔑 <b>Your API Key</b> <i>(abhi copy karke save kar lo, ye dobara nahi dikhegi)</i>\n<code>{esc(raw)}</code>\n')
    return (f"{head}\n{key_part}\n"
            f"📦 Plan: {p['emoji']} <b>{p['name']}</b>\n"
            f"📅 Valid till: <b>{ist(doc['expires_at'])}</b>\n"
            f"⚡ Limit: <b>{doc['daily_limit']:,}</b> requests / day\n\n"
            "<b>Quick start</b>\n"
            f"<code>curl -H \"X-API-Key: YOUR_KEY\" \"{API_PUBLIC_URL}api/v1/movies?q=pushpa\"</code>\n\n"
            f"🌐 Docs + Player: {site_url()}\n"
            "Key kho jaye to /myapi → New Key.")


async def sales_log(client, text):
    """Detailed alert (failures etc.) -> sales channel + owner PM."""
    await safe_send(client, SALES_LOG_CHANNEL, text)
    if OWNERID and OWNERID != SALES_LOG_CHANNEL:
        await safe_send(client, OWNERID, text)  # owner ko direct notification bhi


def sale_post_text(plan_key):
    """Public sales post in the 'New API Purchase!' style (user id hidden)."""
    p = API_PLANS[plan_key]
    when = pytz.utc.localize(utcnow()).astimezone(IST).strftime('%d %b %Y %I:%M %p IST')
    return ('<blockquote>🛍 <b>New API Purchase!</b>\n\n'
            '🆔 ID: <code>**********</code>\n'
            f'💰 Product: {esc("MOVIE API - " + p["name"].upper())}\n'
            '🔢 Quantity: 1\n'
            f'📅 Time: {when}</blockquote>\n\n'
            f'• {esc(SALES_FOOTER)}')


def sale_post_markup():
    return InlineKeyboardMarkup([[InlineKeyboardButton(SALES_BUTTON_TEXT, url=f'https://t.me/{SALES_BOT_USERNAME}')]])


def owner_mention():
    return f'<a href="tg://user?id={OWNERID}">Owner</a>'


# ------------------------------------------------------------- fulfilment
async def fulfill_order(client, order):
    """Called once an order is verified PAID by the gateway. Safe to call many times (atomic claim)."""
    claimed = await api_db.claim_paid(order['order_id'])
    if not claimed:
        return False
    uid, plan_key = order['user_id'], order['plan']
    p = API_PLANS[plan_key]
    try:
        raw, doc, renewal = await api_db.grant(uid, plan_key, username=order.get('username'),
                                               granted_by='purchase', order_id=order['order_id'])
    except Exception as e:
        logger.exception('grant failed after payment %s', order['order_id'])
        await api_db.set_order(order['order_id'], status='PAID_UNFULFILLED', error=str(e))
        await sales_log(client, f"🚨 <b>#API_SALE_FAILED</b>\nUser <code>{uid}</code> ne {p['name']} ka payment kiya "
                                f"(order <code>{esc(order['order_id'])}</code>) par key ban nahi payi.\n"
                                f"Manually do: <code>/giveapi {uid} {plan_key}</code>")
        return False

    # delete the QR/payment message, send the key
    try:
        if order.get('message_id'):
            await client.delete_messages(order['chat_id'], order['message_id'])
    except Exception:
        pass
    await safe_send(client, uid, key_card(raw, doc, renewal),
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🌐 Docs & Player', url=site_url())]]))

    # 1) public sales channel: screenshot style, no user details
    await safe_send(client, SALES_LOG_CHANNEL, sale_post_text(plan_key), reply_markup=sale_post_markup())

    # 2) owner PM: full details (user, order id, revoke command)
    mention = f'<a href="tg://user?id={uid}">{esc(order.get("name") or uid)}</a>'
    uname = f"@{esc(order['username'])}" if order.get('username') else '—'
    if OWNERID:
        await safe_send(client, OWNERID, (
            "💰 <b>#New_API_Sale</b>\n\n"
            f"👤 User: {mention}\n🆔 User ID: <code>{uid}</code>\n🔗 Username: {uname}\n"
            f"📦 Plan: {p['emoji']} <b>{p['name']}</b> ({p['months']} months)\n"
            f"💵 Paid: <b>₹{money(order.get('pay_amount') or p['price'])}</b> (plan price ₹{p['price']})\n"
            f"🧾 Order ID: <code>{esc(order['order_id'])}</code>\n"
            f"🔁 Type: {'Renewal' if renewal else 'New key'}\n"
            f"📅 Valid till: {ist(doc['expires_at'])}\n"
            f"⏰ Time: {ist(utcnow())}\n\n"
            f"Hatana ho to: <code>/revokeapi {uid}</code>"))
    return True


async def expire_order(client, order, reason_text='⌛ Aapka payment order expire ho gaya. Naya order ke liye /buyapi dabaiye.'):
    closed = await api_db.close_if_pending(order['order_id'], 'EXPIRED')
    if closed:
        try:
            if order.get('message_id'):
                await client.delete_messages(order['chat_id'], order['message_id'])
        except Exception:
            pass
        await safe_send(client, order['user_id'], reason_text)


# ------------------------------------------------------------ user commands
@Client.on_message(filters.command(['buyapi', 'plan', 'plans', 'api']) & filters.incoming)
async def buyapi_cmd(client, message):
    if message.chat.type != enums.ChatType.PRIVATE:
        return await message.reply_text(
            '🔑 API key kharidne ke liye bot ke PM mein aaiye 👇',
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(
                '🔑 Buy API Key', url=f'https://t.me/{temp.U_NAME}?start=buyapi')]]))
    await send_plans(client, message)


async def myapi_text(user_id):
    doc = await api_db.get_by_user(user_id)
    if not doc:
        return None, None
    now = utcnow()
    active = doc['status'] == 'active' and doc['expires_at'] > now
    state = '🟢 Active' if active else ('🔴 Revoked' if doc['status'] == 'revoked' else '🟠 Expired')
    p = API_PLANS.get(doc['plan'], {'name': doc['plan'], 'emoji': '🔑'})
    used = doc.get('usage_count', 0) if doc.get('usage_date') == now.strftime('%Y-%m-%d') else 0
    text = ("<b>🔑 MY API KEY</b>\n\n"
            f"Status: {state}\nKey: <code>SHIV••••••••{esc(doc.get('hint'))}MOVIE</code>\n"
            f"Plan: {p['emoji']} <b>{p['name']}</b>\n"
            f"Valid till: <b>{ist(doc['expires_at'])}</b>\n"
            f"Aaj use: <b>{used:,} / {doc['daily_limit']:,}</b>\n"
            f"Total requests: <b>{doc.get('total_requests', 0):,}</b>")
    rows = [[InlineKeyboardButton('💳 Renew / Upgrade', callback_data='buy_api')]]
    if active:
        rows.insert(0, [InlineKeyboardButton('♻️ New Key (purani band)', callback_data='apinewkey')])
    rows.append([InlineKeyboardButton('🌐 Docs & Player', url=site_url())])
    return text, InlineKeyboardMarkup(rows)


@Client.on_message(filters.command('myapi') & filters.private & filters.incoming)
async def myapi_cmd(client, message):
    text, markup = await myapi_text(message.from_user.id)
    if not text:
        return await message.reply_text('Aapke paas abhi koi API key nahi hai.\n/buyapi se kharido.')
    await message.reply_text(text, reply_markup=markup, parse_mode=HTML)


# ---------------------------------------------------------------- callbacks
@Client.on_callback_query(filters.regex(r'^(buy_api$|apiplan#|apichk#|apicancel#|apinewkey|apimykey$)'), group=-5)
async def api_callbacks(client, query):
    try:
        await _api_callbacks(client, query)
    except Exception:
        logger.exception('api callback failed: %s', query.data)
        try:
            await query.answer('Kuch gadbad ho gayi, thodi der baad try karo.', show_alert=True)
        except Exception:
            pass
    query.stop_propagation()  # pmfilter ka catch-all callback ab nahi chalega


async def _api_callbacks(client, query):
    data, user = query.data, query.from_user

    if data == 'buy_api':
        await query.answer()
        try:
            await query.message.edit_text(plans_text(), reply_markup=plans_markup(), parse_mode=HTML,
                                          disable_web_page_preview=True)
        except Exception:  # message is a photo (start menu) -> edit caption
            await query.message.edit_caption(plans_text(), reply_markup=plans_markup(), parse_mode=HTML)
        return

    if data == 'apimykey':
        text, markup = await myapi_text(user.id)
        if not text:
            return await query.answer('Aapke paas abhi koi API key nahi hai. Plan chuniye 👆', show_alert=True)
        await query.answer()
        try:
            await query.message.edit_text(text, reply_markup=markup, parse_mode=HTML)
        except Exception:
            await query.message.edit_caption(text, reply_markup=markup, parse_mode=HTML)
        return

    if data.startswith('apiplan#'):
        plan_key = data.split('#', 1)[1]
        if plan_key not in API_PLANS:
            return await query.answer('Invalid plan', show_alert=True)
        if not PAYMENT_API_KEY:
            return await query.answer('Payment gateway abhi setup nahi hai. Owner se contact karo.', show_alert=True)
        p = API_PLANS[plan_key]
        await query.answer('⏳ Payment ban raha hai…')

        # same user + same plan ka pending order ho to naya mat banao
        existing = await api_db.orders.find_one({'user_id': user.id, 'plan': plan_key, 'status': 'PENDING',
                                                 'created_at': {'$gte': utcnow() - timedelta(seconds=PAYMENT_ORDER_TTL)}})
        if existing:
            order = existing
            try:
                if order.get('message_id'):
                    await client.delete_messages(order['chat_id'], order['message_id'])
            except Exception:
                pass
        else:
            email = PAYMENT_CUSTOMER_EMAIL or f'tg{user.id}@example.com'
            try:
                pay = await create_payment(p['price'], email, f"Movie API {p['name']} - TG {user.id}")
            except PaymentError as e:
                logger.error('create_payment failed: %s', e)
                return await client.send_message(user.id, f'❌ Payment ban nahi paya: <code>{esc(e)}</code>\n'
                                                          'Thodi der baad try karo ya owner ko batao.', parse_mode=HTML)
            order = await api_db.create_order(
                order_id=str(pay['orderId']), user_id=user.id, username=user.username,
                name=user.first_name, plan=plan_key, price=p['price'],
                pay_amount=float(pay.get('payAmount') or p['price']), pay_url=abs_url(pay.get('payUrl')),
                qr_url=abs_url(pay.get('qrImageUrl')), upi_uri=pay.get('upiUri'), chat_id=user.id)

        caption = (f"<b>💳 PAY NOW — {p['emoji']} {p['name']}</b>\n\n"
                   f"💰 Exact amount: <b>₹{money(order['pay_amount'])}</b>\n"
                   "<i>(Bilkul yehi amount pay karo — paise isi se auto-match hote hain)</i>\n\n"
                   f"1️⃣ QR scan karo ya <b>Pay Now</b> dabao\n"
                   f"2️⃣ Payment hote hi key <b>apne aap</b> aa jayegi\n"
                   f"⏳ {PAYMENT_ORDER_TTL // 60} minute mein pay karo\n\n"
                   f"🧾 Order: <code>{esc(order['order_id'])}</code>")
        rows = []
        if order.get('pay_url'):
            rows.append([InlineKeyboardButton('💳 Pay Now', url=order['pay_url'])])
        rows.append([InlineKeyboardButton('✅ Maine pay kar diya (Check)', callback_data=f"apichk#{order['order_id']}")])
        rows.append([InlineKeyboardButton('❌ Cancel', callback_data=f"apicancel#{order['order_id']}")])
        markup = InlineKeyboardMarkup(rows)

        sent = None
        if order.get('qr_url'):
            try:
                sent = await client.send_photo(user.id, order['qr_url'], caption=caption, reply_markup=markup,
                                               parse_mode=HTML)
            except Exception as e:
                logger.warning('QR photo send failed: %s', e)
        if sent is None:
            sent = await client.send_message(user.id, caption, reply_markup=markup, parse_mode=HTML,
                                             disable_web_page_preview=True)
        await api_db.set_order(order['order_id'], message_id=sent.id, chat_id=user.id)
        try:
            await query.message.delete()
        except Exception:
            pass
        return

    if data.startswith('apichk#') or data.startswith('apicancel#'):
        action, order_id = data.split('#', 1)
        order = await api_db.get_order(order_id)
        if not order or order['user_id'] != user.id:
            return await query.answer('Ye order aapka nahi hai ya mila nahi.', show_alert=True)
        if action == 'apicancel':
            if await api_db.close_if_pending(order_id, 'CANCELLED'):
                await query.answer('Order cancel ho gaya.')
                try:
                    await query.message.delete()
                except Exception:
                    pass
            else:
                await query.answer('Ye order ab cancel nahi ho sakta.', show_alert=True)
            return
        if order['status'] in ('PAID', 'PAID_UNFULFILLED'):
            return await query.answer('✅ Payment mil chuka hai, key bhej di gayi hai.', show_alert=True)
        if order['status'] != 'PENDING':
            return await query.answer('Ye order band ho chuka hai. Naya order banao: /buyapi', show_alert=True)
        status = await get_payment_status(order_id)
        if status == 'PAID':
            await query.answer('✅ Payment mil gaya! Key bhej raha hoon…', show_alert=True)
            await fulfill_order(client, order)
        elif status == 'EXPIRED':
            await query.answer('Order expire ho gaya.', show_alert=True)
            await expire_order(client, order)
        else:
            await query.answer('⏳ Abhi payment nahi mila. Pay karne ke 1-2 minute baad dobara check karo.',
                               show_alert=True)
        return

    if data == 'apinewkey':
        await query.answer()
        await query.message.reply_text(
            '⚠️ Nayi key banane par <b>purani key turant band</b> ho jayegi. Continue?', parse_mode=HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('✅ Haan, nayi key do', callback_data='apinewkey_yes'),
                                                InlineKeyboardButton('❌ Nahi', callback_data='apinewkey_no')]]))
        return

    if data == 'apinewkey_yes':
        raw = await api_db.regenerate(user.id)
        if not raw:
            return await query.answer('Active key nahi mili.', show_alert=True)
        await query.answer()
        await query.message.edit_text(f'♻️ <b>Nayi API key</b>\n<code>{esc(raw)}</code>\n\nPurani key band ho gayi.',
                                      parse_mode=HTML)
        return

    if data == 'apinewkey_no':
        await query.answer('Cancelled')
        await query.message.delete()


# ---------------------------------------------------------------- owner tools
def _owner_help():
    return ("<b>👑 API OWNER COMMANDS</b>\n\n"
            "<code>/giveapi USER_ID beta|business [days]</code> — plan do (active ho to time badh jata hai)\n"
            "<code>/revokeapi USER_ID [reason]</code> — key/plan hata do\n"
            "<code>/apiinfo USER_ID</code> — user ki key ki detail\n"
            "<code>/apiusers [page]</code> — saari keys\n"
            "<code>/apisales</code> — sales + revenue\n"
            "<code>/syncapi</code> — saari movies API database mein sync karo")


@Client.on_message(filters.command('apihelp') & OWNER_FILTER)
async def apihelp_cmd(client, message):
    await message.reply_text(_owner_help(), parse_mode=HTML)


@Client.on_message(filters.command('giveapi') & OWNER_FILTER)
async def giveapi_cmd(client, message):
    args = message.command[1:]
    if len(args) < 2 or not args[0].lstrip('-').isdigit() or args[1].lower() not in API_PLANS:
        return await message.reply_text('Usage: <code>/giveapi USER_ID beta|business [days]</code>', parse_mode=HTML)
    uid, plan_key = int(args[0]), args[1].lower()
    days = int(args[2]) if len(args) > 2 and args[2].isdigit() else None
    name = username = None
    try:
        u = await client.get_users(uid)
        name, username = u.first_name, u.username
    except Exception:
        pass
    raw, doc, renewal = await api_db.grant(uid, plan_key, days=days, username=username,
                                           granted_by=f'owner:{message.from_user.id}')
    p = API_PLANS[plan_key]
    sent = await safe_send(client, uid, key_card(raw, doc, renewal).replace('Payment received', 'Plan activated'))
    await message.reply_text(
        f"✅ {p['emoji']} <b>{p['name']}</b> de diya → <code>{uid}</code>\n"
        f"Valid till: {ist(doc['expires_at'])}\n"
        + ('(Active key thi — time badha diya)\n' if renewal else f'Key: <code>{esc(raw)}</code>\n')
        + ('' if sent else '\n⚠️ User ko PM nahi gaya (bot start nahi kiya). Key upar se de do.'),
        parse_mode=HTML)
    await safe_send(client, SALES_LOG_CHANNEL,
                    f"🎁 <b>#API_Granted_By_Owner</b>\nUser: <a href=\"tg://user?id={uid}\">{esc(name or uid)}</a> "
                    f"(<code>{uid}</code>)\nPlan: {p['emoji']} {p['name']}\nValid till: {ist(doc['expires_at'])}\n"
                    f"By: <code>{message.from_user.id}</code>")


@Client.on_message(filters.command('revokeapi') & OWNER_FILTER)
async def revokeapi_cmd(client, message):
    args = message.command[1:]
    if not args or not args[0].lstrip('-').isdigit():
        return await message.reply_text('Usage: <code>/revokeapi USER_ID [reason]</code>', parse_mode=HTML)
    uid = int(args[0])
    reason = ' '.join(args[1:]) or 'owner action'
    n = await api_db.revoke(uid, reason)
    if not n:
        return await message.reply_text('Is user ki koi key nahi mili.')
    await message.reply_text(f'🗑️ <code>{uid}</code> ki API key hata di gayi.', parse_mode=HTML)
    await safe_send(client, uid, f'🚫 Aapki API key band kar di gayi hai.\nReason: {esc(reason)}')
    await safe_send(client, SALES_LOG_CHANNEL,
                    f"🚫 <b>#API_Revoked</b>\nUser: <code>{uid}</code>\nReason: {esc(reason)}\nBy: <code>{message.from_user.id}</code>")


@Client.on_message(filters.command('apiinfo') & OWNER_FILTER)
async def apiinfo_cmd(client, message):
    args = message.command[1:]
    if not args or not args[0].lstrip('-').isdigit():
        return await message.reply_text('Usage: <code>/apiinfo USER_ID</code>', parse_mode=HTML)
    text, _ = await myapi_text(int(args[0]))
    await message.reply_text(text or 'Is user ki koi key nahi.', parse_mode=HTML)


@Client.on_message(filters.command('apiusers') & OWNER_FILTER)
async def apiusers_cmd(client, message):
    page = int(message.command[1]) if len(message.command) > 1 and message.command[1].isdigit() else 1
    docs, total = await api_db.list_keys(page)
    if not docs:
        return await message.reply_text('Koi key nahi mili.')
    now, lines = utcnow(), []
    for d in docs:
        live = d['status'] == 'active' and d['expires_at'] > now
        lines.append(f"{'🟢' if live else '🔴'} <code>{d['user_id']}</code> {API_PLANS.get(d['plan'], {}).get('emoji', '')}"
                     f"{esc(d['plan'])} • till {d['expires_at'].strftime('%d %b %y')} • {d.get('total_requests', 0):,} req")
    await message.reply_text(f'<b>🔑 API USERS</b> ({total}) — page {page}\n\n' + '\n'.join(lines), parse_mode=HTML)


@Client.on_message(filters.command('apisales') & OWNER_FILTER)
async def apisales_cmd(client, message):
    summary = await api_db.sales_summary()
    counts = await api_db.counts()
    recent = await api_db.recent_sales(10)
    total_amt = sum(s.get('amount', 0) for s in summary)
    lines = [f"{API_PLANS.get(s['_id'], {}).get('emoji', '')} {esc(s['_id'])}: {s['count']} sales • ₹{money(s['amount'])}"
             for s in summary] or ['Abhi koi sale nahi.']
    rec = [f"• <code>{o['user_id']}</code> {esc(o['plan'])} ₹{money(o.get('pay_amount', 0))} — {ist(o.get('paid_at'))}"
           for o in recent]
    await message.reply_text(
        "<b>💰 API SALES</b>\n\n" + '\n'.join(lines) + f"\n\n<b>Total: ₹{money(total_amt)}</b> (gateway fee se pehle)\n"
        f"Active keys: {counts['keys_active']} / {counts['keys_total']}\nMovies in API DB: {counts['movies']:,}\n\n"
        + ('<b>Recent</b>\n' + '\n'.join(rec) if rec else ''), parse_mode=HTML)


@Client.on_message(filters.command('syncapi') & OWNER_FILTER)
async def syncapi_cmd(client, message):
    status = await message.reply_text('⏳ Movies API database mein sync ho rahi hain…')

    async def progress(n):
        if n % 5000 == 0:
            try:
                await status.edit_text(f'⏳ Sync chal raha hai… {n:,} movies')
            except Exception:
                pass
    try:
        up, removed = await api_db.sync_movies(Media, Media2, progress=progress)
    except Exception as e:
        logger.exception('syncapi failed')
        return await status.edit_text(f'❌ Sync fail: <code>{esc(e)}</code>', parse_mode=HTML)
    await status.edit_text(f'✅ Sync complete\nSaved/updated: <b>{up:,}</b>\nRemoved (deleted files): <b>{removed:,}</b>',
                           parse_mode=HTML)


# ------------------------------------------------------- background workers
async def _payment_watcher(client):
    """Har 15 sec: pending orders gateway se check karo (bot restart ke baad bhi chalta hai)."""
    await asyncio.sleep(10)
    grace = PAYMENT_ORDER_TTL + 300
    while True:
        try:
            if PAYMENT_API_KEY:
                for order in await api_db.pending_orders(7 * 86400):
                    age = (utcnow() - order['created_at']).total_seconds()
                    status = await get_payment_status(order['order_id'])
                    if status == 'PAID':
                        await fulfill_order(client, order)
                    elif status == 'EXPIRED' or age > grace:
                        await expire_order(client, order)
                    await asyncio.sleep(0.4)
        except Exception:
            logger.exception('payment watcher error')
        await asyncio.sleep(15)


async def _expiry_watcher(client):
    await asyncio.sleep(30)
    while True:
        try:
            for d in await api_db.pop_expired():
                await safe_send(client, d['user_id'],
                                '⌛ <b>Aapki API key ki validity khatam ho gayi.</b>\nRenew karne ke liye /buyapi dabaiye.')
                await asyncio.sleep(0.5)
        except Exception:
            logger.exception('expiry watcher error')
        await asyncio.sleep(600)


async def _first_sync():
    await asyncio.sleep(20)
    try:
        if await api_db.movies.estimated_document_count() == 0:
            up, _ = await api_db.sync_movies(Media, Media2)
            logger.info('API movie database filled: %s movies', up)
    except Exception:
        logger.exception('initial API sync failed')


def start_api_tasks(client):
    loop = client.loop
    loop.create_task(api_db.ensure_indexes())
    loop.create_task(_payment_watcher(client))
    loop.create_task(_expiry_watcher(client))
    loop.create_task(_first_sync())
