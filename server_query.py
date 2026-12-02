from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import re

import client_session
from server_transport import QueryError, QueryProtocol as Protocol, Transport
from runtime_paths import APP_ROOT

TICKS_PER_SECOND = 10_000_000
ISO_DATE = re.compile(r'^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:\.(\d{1,7}))?(Z|[+-]\d\d:\d\d)?$')


def recruited_ticks(value):
    if isinstance(value, bool):
        raise ValueError('募集记录时间格式无效。')
    if isinstance(value, int):
        return value & ((1 << 62) - 1)
    if not isinstance(value, str) or not (match := ISO_DATE.fullmatch(value)):
        raise ValueError('募集记录时间格式无效。')
    day, clock, fraction, offset = match.groups()
    date = dt.datetime.fromisoformat(day + 'T' + clock)
    if offset and offset != 'Z':
        date = date.replace(tzinfo=dt.timezone(dt.timedelta(
            minutes=(1 if offset[0] == '+' else -1) * (int(offset[1:3]) * 60 + int(offset[4:6]))))).astimezone(dt.timezone.utc).replace(tzinfo=None)
    span = date - dt.datetime(1, 1, 1)
    return (span.days * 86400 + span.seconds) * TICKS_PER_SECOND + int((fraction or '').ljust(7, '0'))


def history_document(account_id, packet):
    records = packet.get('GachaHistoryDBs')
    if not isinstance(records, list):
        raise QueryError('服务器募集记录格式不匹配。', protocol=Protocol.Shop_GachaHistory)
    from history_store import normalize
    result = []
    for row in records:
        if not isinstance(row, dict):
            raise ValueError('募集记录格式无效。')
        result.append(normalize({
            'RecruitedAtTicks': recruited_ticks(row.get('RecruitedAt')),
            **{name: row.get(name) for name in ('ShopRecruitId', 'RecruitCount', 'CharacterId')},
            'SeqInBatch': row.get('SeqInBatch', 0)}))
    return {'account': {'id': str(account_id)}, 'records': result, 'loaded_count': len(result), 'source': 'server'}


def query(root=APP_ROOT, *, account_id=None, progress=lambda _: None):
    root = Path(root)
    session, endpoint = client_session.load(root,account_id)
    progress('正在查询服务器募集记录…')
    try:
        packet = Transport(root, endpoint).request(Protocol.Shop_GachaHistory, {}, session)
        return history_document(session.session_key['AccountServerId'], packet)
    except QueryError as error:
        if error.code in (33000,33001,33002,33003,33004,33005,33006,33007):
            raise QueryError('该账号登录态已失效，请在设置中手动重新登录，或从游戏初始化登录态。', code=error.code) from None
        if error.code==404:
            raise QueryError('该账号登录态未通过查询，请在设置中手动重新登录。',code=error.code) from None
        raise
    finally:
        client_session.save(root, session, endpoint)


def main():
    parser = argparse.ArgumentParser(description='从日服服务器查询募集记录')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        document = query(progress=print)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(args.output.suffix + '.tmp')
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(args.output)
        print(f"已读取账号 {document['account']['id']} 的 {len(document['records'])} 条募集记录。")
        return 0
    except (QueryError, ValueError, OSError) as error:
        print(str(error))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
