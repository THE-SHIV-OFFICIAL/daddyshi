"""Client for https://betapaymentgateway.up.railway.app  (UPI gateway with auto verification)."""
import logging
import aiohttp
from info import PAYMENT_BASE_URL, PAYMENT_API_KEY

logger = logging.getLogger(__name__)
_TIMEOUT = aiohttp.ClientTimeout(total=20)


class PaymentError(Exception):
    pass


def _headers():
    if not PAYMENT_API_KEY:
        raise PaymentError('PAYMENT_API_KEY set nahi hai (env variable).')
    return {'Authorization': f'Bearer {PAYMENT_API_KEY}', 'Content-Type': 'application/json'}


def _unwrap(js):
    """Gateway answers either flat or nested under order/data - accept both."""
    if not isinstance(js, dict):
        raise PaymentError('Gateway ka response samajh nahi aaya.')
    for key in ('order', 'data'):
        if isinstance(js.get(key), dict):
            merged = dict(js)
            merged.update(js[key])
            return merged
    return js


async def create_payment(amount, email, note):
    """POST /api/v1/payments/create -> dict(orderId, payAmount, qrImageUrl, upiUri, payUrl)"""
    body = {'amount': amount, 'customerEmail': email, 'note': note}
    try:
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as s:
            async with s.post(f'{PAYMENT_BASE_URL}/api/v1/payments/create', json=body, headers=_headers()) as r:
                js = await r.json(content_type=None)
                if r.status >= 400:
                    raise PaymentError(str((js or {}).get('error') or (js or {}).get('message') or f'HTTP {r.status}'))
    except aiohttp.ClientError as e:
        raise PaymentError(f'Gateway se connect nahi hua: {e}')
    data = _unwrap(js)
    if not data.get('orderId'):
        raise PaymentError(f'orderId nahi mila: {js}')
    return data


async def get_payment_status(order_id):
    """GET /api/v1/payments/ORDER_ID -> 'PENDING' | 'PAID' | 'EXPIRED' (or None on error)"""
    try:
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as s:
            async with s.get(f'{PAYMENT_BASE_URL}/api/v1/payments/{order_id}', headers=_headers()) as r:
                js = await r.json(content_type=None)
                if r.status >= 400:
                    logger.warning('payment status HTTP %s for %s: %s', r.status, order_id, js)
                    return None
    except (aiohttp.ClientError, PaymentError) as e:
        logger.warning('payment status check failed for %s: %s', order_id, e)
        return None
    data = _unwrap(js)
    status = str(data.get('status') or '').upper()
    if status == 'PAID' and js.get('verified') is False:
        return 'PENDING'
    return status or None
