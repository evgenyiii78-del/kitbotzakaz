import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main as bot


def order(oid=101, status=1):
    return {
        'id': oid, 'status': status, 'createdDate': 1763350000,
        'deliveryDateFrom': 1763450000,
        'products': [{'name': 'Тестовый торт', 'count': 1, 'sum': '1000',
                      'currencyCode': 'RUB', 'selectedProperties': []}],
    }


class OrderTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old_path = bot.DATABASE_PATH
        bot.DATABASE_PATH = Path(self.tmp.name) / 'orders.db'
        self.addCleanup(setattr, bot, 'DATABASE_PATH', self.old_path)
        bot.init_db()
        with bot.db() as conn:
            conn.execute('INSERT INTO shops_initialized(shop_id) VALUES(1)')

    def add_existing(self, status=1, notified=1, oid=101, chat=None, mid=None):
        payload = json.dumps(order(oid, status))
        with bot.db() as conn:
            conn.execute('''INSERT INTO orders
                (shop_id,order_id,payload,notified,status_code,message_id,message_chat_id)
                VALUES (1,?,?,?,?,?,?)''', (oid, payload, notified, status, mid, chat))

    def test_new_order_notified_once_and_message_id_saved(self):
        bot.sync_shop_orders(1, {101: order()})
        with mock.patch.object(bot, 'tg_send', return_value={'message_id': 777}) as send:
            bot.deliver_shop_updates(1, 'КиТ', -100001)
            bot.deliver_shop_updates(1, 'КиТ', -100001)
        self.assertEqual(send.call_count, 1)
        with bot.db() as conn:
            self.assertEqual(conn.execute(
                'SELECT notified,message_id,message_chat_id FROM orders WHERE order_id=101'
            ).fetchone(), (1, 777, -100001))

    def test_status_change_edits_card_and_sends_one_alert(self):
        self.add_existing(status=1, chat=-100001, mid=55)
        bot.sync_shop_orders(1, {101: order(status=2)})
        bot.sync_shop_orders(1, {101: order(status=2)})
        with bot.db() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM status_events').fetchone()[0], 1)
        with mock.patch.object(bot, 'tg_edit', return_value={}) as edit, mock.patch.object(
                bot, 'tg_send', return_value={'message_id': 99}) as send:
            bot.deliver_shop_updates(1, 'КиТ', -100001)
            bot.deliver_shop_updates(1, 'КиТ', -100001)
        self.assertEqual(edit.call_count, 1)
        self.assertEqual(send.call_count, 1)
        self.assertIn('Принят', edit.call_args.args[2])
        self.assertIn('Принят', send.call_args.args[1])
        self.assertNotIn('Новый', send.call_args.args[1])
        self.assertNotIn('Предыдущий статус', send.call_args.args[1])
        with bot.db() as conn:
            self.assertEqual(conn.execute('SELECT delivered FROM status_events').fetchone()[0], 1)

    def test_old_legacy_order_without_message_gets_new_card_at_next_change(self):
        payload = json.dumps(order(status=1))
        with bot.db() as conn:
            conn.execute('INSERT INTO orders(shop_id,order_id,payload,notified) VALUES(1,101,?,1)', (payload,))
        bot.sync_shop_orders(1, {101: order(status=4)})
        with mock.patch.object(bot, 'tg_send', return_value={'message_id': 33}) as send:
            bot.deliver_shop_updates(1, 'КиТ', 100)
        self.assertEqual(send.call_count, 2)  # card + status event
        with bot.db() as conn:
            self.assertEqual(conn.execute('SELECT message_id FROM orders').fetchone()[0], 33)

    def test_first_sync_does_not_replay_existing_orders(self):
        with bot.db() as conn:
            conn.execute('DELETE FROM shops_initialized WHERE shop_id=1')
        self.assertTrue(bot.sync_shop_orders(1, {101: order()}))
        with bot.db() as conn:
            self.assertEqual(conn.execute('SELECT notified FROM orders').fetchone()[0], 1)
        with mock.patch.object(bot, 'tg_send') as send:
            bot.deliver_shop_updates(1, 'КиТ', -100001)
            send.assert_not_called()

    def test_timeout_isolated_and_confirmed_after_restart(self):
        bot.sync_shop_orders(1, {101: order(), 102: order(102)})
        bot.sync_shop_orders(1, {101: order(status=2)})
        with mock.patch.object(bot, 'tg_send', side_effect=[TimeoutError(), {'message_id': 2}]) as send:
            bot.deliver_shop_updates(1, 'КиТ', 55)
            bot.init_db()
            bot.deliver_shop_updates(1, 'КиТ', 55)
            self.assertEqual(send.call_count, 2)
        with mock.patch.object(bot, 'chat_id', return_value=55), mock.patch.object(bot, 'tg_send'):
            bot.handle_update({'message': {'chat': {'type': 'private', 'id': 55},
                                          'text': '/sent 1 101 17'}})
        with bot.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM sending').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT message_id FROM orders ORDER BY order_id').fetchall(),
                             [(17,), (2,)])
            self.assertEqual(c.execute('SELECT old_status,new_status FROM status_events').fetchall(),
                             [(1, 2)])

    def test_menu_displays_delivery_time_and_configured_interval(self):
        self.add_existing(status=2)
        with mock.patch.object(bot, 'POLL_SECONDS', 60):
            home, _ = bot.menu_home()
        self.assertIn('60 сек.', home)
        self.assertIn('Ждут принятия', home)
        self.assertIn('Доставка с', bot.menu_section('a')[0])

    def test_migration_keeps_existing_orders(self):
        with bot.db() as conn:
            conn.execute('DROP TABLE orders')
            conn.execute('''CREATE TABLE orders(shop_id INTEGER,order_id INTEGER,payload TEXT,
                           notified INTEGER, PRIMARY KEY(shop_id,order_id))''')
            conn.execute('INSERT INTO orders VALUES(1,101,?,1)', (json.dumps(order()),))
        bot.init_db()
        with bot.db() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM orders').fetchone()[0], 1)
            cols = {row[1] for row in conn.execute('PRAGMA table_info(orders)')}
            self.assertTrue({'status_code', 'message_id', 'message_chat_id'} <= cols)

    def test_old_unfinished_orders_are_checked(self):
        self.add_existing(status=2)
        with mock.patch.object(bot, 'fetch_order_detail', return_value=order(status=4)) as fetch:
            fresh = {}
            bot.refresh_stored_orders(1, fresh)
        fetch.assert_called_once_with(1, 101)
        self.assertEqual(fresh[101]['status'], 4)

    def test_missing_old_order_backoff_survives_restart_and_recovers(self):
        self.add_existing(status=2, oid=101)
        self.add_existing(status=2, oid=102)
        response = bot.requests.Response()
        response.status_code = 404
        error = bot.requests.HTTPError(response=response)

        def detail(shop, oid):
            if oid == 101:
                raise error
            return order(oid, 2)

        with mock.patch.object(bot.time, 'time', return_value=100000), mock.patch.object(
                bot, 'fetch_order_detail', side_effect=detail) as fetch:
            fresh = {}
            bot.refresh_stored_orders(1, fresh)
            self.assertIn(102, fresh)
            self.assertNotIn(101, fresh)
            self.assertEqual(fetch.call_count, 2)
        with bot.db() as c:
            self.assertEqual(c.execute('SELECT status_code,detail_404_count,detail_retry_at FROM orders WHERE order_id=101').fetchone(),
                             (2, 1, 100900))
        bot.init_db()
        with mock.patch.object(bot.time, 'time', return_value=100030), mock.patch.object(
                bot, 'fetch_order_detail', side_effect=detail) as fetch:
            bot.refresh_stored_orders(1, {})
            fetch.assert_called_once_with(1, 102)
        with mock.patch.object(bot.time, 'time', return_value=100900), mock.patch.object(
                bot, 'fetch_order_detail', side_effect=detail):
            bot.refresh_stored_orders(1, {})
        with bot.db() as c:
            self.assertEqual(c.execute('SELECT detail_404_count,detail_retry_at FROM orders WHERE order_id=101').fetchone(),
                             (2, 102700))
        # A successful list/detail response resets the delay immediately.
        bot.sync_shop_orders(1, {101: order(101, 2)})
        with bot.db() as c:
            self.assertEqual(c.execute('SELECT detail_404_count,detail_retry_at FROM orders WHERE order_id=101').fetchone(),
                             (0, 0))

    def test_completed_orders_are_not_rechecked(self):
        self.add_existing(status=3)
        with mock.patch.object(bot, 'fetch_order_detail') as fetch:
            bot.refresh_stored_orders(1, {})
        fetch.assert_not_called()

    def test_telegram_failure_keeps_pending_event(self):
        self.add_existing(status=1, chat=-10001, mid=1)
        bot.sync_shop_orders(1, {101: order(status=2)})
        with mock.patch.object(bot, 'tg_edit', side_effect=ConnectionError('Telegram unavailable')):
            bot.deliver_shop_updates(1, 'КиТ', -10001)
        with bot.db() as conn:
            self.assertEqual(conn.execute('SELECT delivered FROM status_events').fetchone()[0], 0)
        with bot.db() as conn:
            conn.execute('UPDATE orders SET retry_at=0')
        with mock.patch.object(bot, 'tg_edit', return_value={}), mock.patch.object(
                bot, 'tg_send', return_value={'message_id': 2}):
            bot.deliver_shop_updates(1, 'КиТ', -10001)
        with bot.db() as conn:
            self.assertEqual(conn.execute('SELECT delivered FROM status_events').fetchone()[0], 1)

    def test_route_switch_recreates_card_in_new_group(self):
        self.add_existing(status=1, chat=100, mid=10)
        bot.sync_shop_orders(1, {101: order(status=4)})
        with mock.patch.object(bot, 'tg_edit') as edit, mock.patch.object(
                bot, 'tg_send', return_value={'message_id': 222}) as send:
            bot.deliver_shop_updates(1, 'КиТ', 200)
        edit.assert_not_called()
        self.assertEqual(send.call_count, 2)
        with bot.db() as conn:
            self.assertEqual(conn.execute(
                'SELECT message_chat_id,message_id FROM orders').fetchone(), (200, 222))

    def test_teststatus_is_telegram_only(self):
        with mock.patch.object(bot, 'chat_id', return_value=55), mock.patch.object(
                bot, 'tg_send', return_value={'message_id': 444}) as send, mock.patch.object(
                bot, 'tg_edit', return_value={}) as edit, mock.patch.object(
                bot, 'flowwow') as flowwow:
            bot.handle_update({'message': {
                'chat': {'type': 'private', 'id': 55},
                'from': {'id': 55}, 'text': '/teststatus'}})
        self.assertEqual(send.call_count, 2)
        edit.assert_called_once()
        flowwow.assert_not_called()


    def test_menu_categories_and_filtering(self):
        cases = [(101, 1, 'n'), (102, 2, 'a'), (103, 5, 'a'),
                 (104, 4, 'd'), (105, 11, 'd'), (106, 3, 'c'),
                 (107, 7, 'p'), (108, 99, 'o')]
        for oid, status, _ in cases:
            self.add_existing(status=status, oid=oid)
        counts = bot.menu_counts(bot.stored_orders())
        self.assertEqual(counts, {'n': 1, 'a': 2, 'd': 2, 'p': 1, 'c': 1, 'o': 1})
        for oid, status, category in cases:
            body, markup = bot.menu_section(category)
            self.assertIn('Открыть', str(markup))
            self.assertIn(f'№{oid}', body)
        home, markup = bot.menu_home()
        self.assertIn('Новые', str(markup))
        self.assertIn('На доставке', str(markup))
        self.assertIn('Принятые', str(markup))
        self.assertIn('Всего в базе: <b>8</b>', home)

    def test_menu_callback_owner_can_navigate_and_view_order(self):
        self.add_existing(status=2, oid=432, chat=-10011)
        bot.put_config('notify_chat_id', -10011)
        query = {'id': 'callback-1', 'data': 'km:a:0',
                 'from': {'id': 55}, 'message': {'message_id': 7,
                     'chat': {'id': -10011, 'type': 'supergroup'}}}
        with mock.patch.object(bot, 'chat_id', return_value=55), mock.patch.object(
                bot, 'tg_call', return_value=True) as send_api, mock.patch.object(
                bot, 'tg_edit', return_value={}) as edit:
            bot.handle_callback(query)
            self.assertIn('Принятые', edit.call_args.args[2])
            self.assertEqual(send_api.call_args.args[0], 'answerCallbackQuery')
            query['data'] = 'km:v:1:432:a:0'
            bot.handle_callback(query)
            self.assertIn('№ 432', edit.call_args.args[2])

    def test_menu_callback_denies_unrelated_group_member(self):
        self.add_existing(status=2)
        bot.put_config('notify_chat_id', -10011)
        query = {'id': 'callback-2', 'data': 'km:a:0',
                 'from': {'id': 99}, 'message': {'message_id': 7,
                     'chat': {'id': -10022, 'type': 'supergroup'}}}
        with mock.patch.object(bot, 'chat_id', return_value=55), mock.patch.object(
                bot, 'tg_call', return_value=True) as send_api, mock.patch.object(
                bot, 'tg_edit', return_value={}) as edit:
            bot.handle_callback(query)
            edit.assert_not_called()
            self.assertIn('подключённой группе', send_api.call_args.args[1]['text'])

    def test_group_member_can_browse_and_cannot_administer(self):
        self.add_existing(status=2)
        bot.put_config('notify_chat_id', -10011)
        query = {'id': 'callback-member', 'data': 'km:a:0',
                 'from': {'id': 99}, 'message': {'message_id': 7,
                     'chat': {'id': -10011, 'type': 'supergroup'}}}
        msg = {'message': {'chat': {'id': -10011, 'type': 'supergroup'},
                           'from': {'id': 99}, 'text': '/menu@zakazKiT_bot'}}
        with mock.patch.object(bot, 'chat_id', return_value=55), mock.patch.object(
                bot, 'tg_call', return_value=True), mock.patch.object(
                bot, 'tg_edit') as edit, mock.patch.object(bot, 'tg_send') as send:
            bot.handle_callback(query)
            self.assertIn('Принятые', edit.call_args.args[2])
            bot.handle_update(msg)
            self.assertIn('inline_keyboard', send.call_args.kwargs['reply_markup'])
            for command in ('/queue', '/retry 1 101', '/sent 1 101', '/status', '/test', '/teststatus'):
                msg['message']['text'] = command
                bot.handle_update(msg)
                self.assertIn('только владельцу', send.call_args.args[1])
            for command in ('/unbindgroup', '/bindgroup', '/private'):
                msg['message']['text'] = command
                bot.handle_update(msg)
                self.assertEqual(bot.get_config('notify_chat_id'), '-10011')
            msg['message']['chat']['id'] = -10022
            msg['message']['text'] = '/bindgroup'
            bot.handle_update(msg)
            self.assertEqual(bot.get_config('notify_chat_id'), '-10011')

    def test_menu_command_in_private_chat(self):
        self.add_existing(status=4)
        with mock.patch.object(bot, 'chat_id', return_value=55), mock.patch.object(
                bot, 'tg_send', return_value={'message_id': 7}) as send:
            bot.handle_update({'message': {'chat': {'id': 55, 'type': 'private'},
                                           'from': {'id': 55}, 'text': '/menu'}})
            self.assertIn('inline_keyboard', send.call_args.kwargs['reply_markup'])
            self.assertIn('Кондитерская КиТ', send.call_args.args[1])

    def test_menu_pages_and_order_details(self):
        for i in range(13):
            self.add_existing(status=1, oid=100 + i)
        body, markup = bot.menu_section('n', 1)
        self.assertIn('Страница 2 из 3', body)
        self.assertEqual(len(markup['inline_keyboard']), 8)  # 6 items, pager, navigation
        body, markup = bot.render_menu_callback('km:v:1:102:n:0')
        self.assertIn('№ 102', body)
        self.assertIn('К списку', str(markup))

    def test_configure_telegram_menu_calls_correct_methods(self):
        with mock.patch.object(bot, 'tg_call', return_value=True) as api:
            bot.configure_telegram_menu()
        self.assertEqual([x.args[0] for x in api.call_args_list],
                         ['setMyCommands', 'setChatMenuButton'])
        commands = api.call_args_list[0].args[1]['commands']
        self.assertIn('menu', [c['command'] for c in commands])


    def test_order_contact_fields(self):
        item = order(status=2)
        item['user'] = {'phone': '+7 900 000 00 01'}
        item['recipient'] = {'phone': '+7 900 000 00 02'}
        card = bot.format_order(item, 'КиТ')
        self.assertNotIn('+7 900', card)
        self.assertIn('km:phone:u:1:101', str(bot.photo_keyboard(1, 101)))
        self.assertIn('km:phone:r:1:101', str(bot.photo_keyboard(1, 101)))

    def test_phone_request_fresh_bound_group_only(self):
        self.add_existing(status=2)
        bot.put_config('notify_chat_id', -10011)
        item = order(status=2)
        item['user'] = {'phone': '+7 900 000 00 01'}
        query = {'id': 'phone', 'data': 'km:phone:u:1:101', 'from': {'id': 55},
                 'message': {'chat': {'id': -10011, 'type': 'supergroup'}, 'message_id': 7}}
        with mock.patch.object(bot, 'chat_id', return_value=55), mock.patch.object(
                bot, 'fetch_order_detail', return_value=item) as fetch, mock.patch.object(
                bot, 'tg_call'), mock.patch.object(bot, 'tg_send') as send:
            bot.handle_callback(query)
            fetch.assert_called_once_with(1, 101)
            self.assertEqual(send.call_args.args[0], -10011)
            self.assertEqual(send.call_args.kwargs['reply_to'], 7)
            self.assertIn('+7 900 000 00 01', send.call_args.args[1])
            query['from']['id'] = 99
            bot.handle_callback(query)
            self.assertEqual(fetch.call_count, 2)
            query['message']['chat']['id'] = -10022
            bot.handle_callback(query)
            self.assertEqual(fetch.call_count, 2)
            query['message']['chat'] = {'id': 99, 'type': 'private'}
            bot.handle_callback(query)
            self.assertEqual(fetch.call_count, 2)

    def test_phone_unavailable_does_not_use_cached_number(self):
        self.add_existing(status=2)
        with mock.patch.object(bot, 'fetch_order_detail', return_value=order(status=2)), mock.patch.object(
                bot, 'tg_send') as send:
            bot.request_order_phone(55, 1, 101, 'r')
        self.assertIn('Flowwow не передал номер', send.call_args.args[1])

    def test_live_accepted_filter_uses_no_date_and_orders_by_delivery(self):
        first = order(102, 2)
        second = order(101, 5)
        first['deliveryDateFrom'] += 86400
        with mock.patch.object(bot, 'fetch_shops', return_value={1: 'КиТ'}), mock.patch.object(
                bot, 'fetch_orders', side_effect=[[first, order(103, 4)], [second]]) as fetch:
            rows = bot.fetch_accepted_orders()
        self.assertEqual(fetch.call_args_list, [mock.call(1, status=2), mock.call(1, status=5)])
        self.assertEqual([o['id'] for _, o in rows], [101, 102])

    def test_accepted_filter_is_sent_to_flowwow(self):
        with mock.patch.object(bot, 'flowwow', return_value={'items': [order(status=2)], 'total': 1}) as api:
            self.assertEqual(len(bot.fetch_orders(1, status=2)), 1)
        self.assertEqual(api.call_args.kwargs['params'], {'shopId': 1, 'limit': 100, 'status': 2})

    def test_accepted_all_messages_are_not_truncated(self):
        rows = [('КиТ', order(i, 2)) for i in range(100, 200)]
        messages = bot.accepted_messages(rows)
        self.assertGreater(len(messages), 1)
        for message in messages:
            self.assertLessEqual(len(message.encode('utf-16-le')) // 2, 3500)
        body = '\n'.join(messages)
        for i in range(100, 200):
            self.assertIn(f'№{i}</b>', body)

    def test_accepted_command_authorized_group(self):
        bot.put_config('notify_chat_id', -10011)
        msg = {'message': {'chat': {'id': -10011, 'type': 'supergroup'},
                           'from': {'id': 55}, 'text': '/accepted@zakazKiT_bot'}}
        with mock.patch.object(bot, 'chat_id', return_value=55), mock.patch.object(
                bot, 'fetch_accepted_orders', return_value=[('КиТ', order(status=2))]) as fetch, mock.patch.object(
                bot, 'tg_send') as send:
            bot.handle_update(msg)
            fetch.assert_called_once()
            self.assertIn('№101', send.call_args.args[1])
            msg['message']['from']['id'] = 99
            bot.handle_update(msg)
            self.assertEqual(fetch.call_count, 2)
            msg['message']['chat']['id'] = -10022
            bot.handle_update(msg)
            self.assertEqual(fetch.call_count, 2)
            msg['message']['chat'] = {'id': 99, 'type': 'private'}
            bot.handle_update(msg)
            self.assertEqual(fetch.call_count, 2)

    def test_accepted_api_failure_does_not_claim_empty_list(self):
        with mock.patch.object(bot, 'fetch_accepted_orders', side_effect=RuntimeError), mock.patch.object(
                bot, 'tg_send') as send:
            bot.send_accepted_orders(55)
        self.assertIn('Не удалось', send.call_args.args[1])


    def test_catalog_preview_in_card_and_no_separate_photo(self):
        item = order(status=1)
        item['products'][0]['images'] = ['https://example.com/a.jpg']
        item['products'].append({'name': 'Второй торт', 'images': ['https://example.com/b.jpg']})
        bot.sync_shop_orders(1, {101: item})
        with mock.patch.object(bot, 'tg_call') as api, mock.patch.object(
                bot, 'tg_send', return_value={'message_id': 13}) as send:
            bot.deliver_shop_updates(1, 'КиТ', 55)
            bot.deliver_shop_updates(1, 'КиТ', 55)
        api.assert_not_called()
        send.assert_called_once()
        card = send.call_args.args[1]
        self.assertIn('https://example.com/b.jpg', card)
        self.assertEqual(bot.card_preview_options(card),
                         {'url': 'https://example.com/a.jpg', 'prefer_small_media': True, 'show_above_text': False})
        self.assertIn('km:phone:u:1:101', str(send.call_args.kwargs['reply_markup']))
        item['status'] = 2
        bot.sync_shop_orders(1, {101: item})
        with mock.patch.object(bot, 'tg_call') as api, mock.patch.object(bot, 'tg_edit') as edit, mock.patch.object(
                bot, 'tg_send', return_value={'message_id': 14}):
            bot.deliver_shop_updates(1, 'КиТ', 55)
        api.assert_not_called()
        edit.assert_called_once()
        self.assertIn('https://example.com/a.jpg', edit.call_args.args[2])

    def test_compact_delivery_same_day_and_overnight(self):
        first = int(bot.datetime(2026, 11, 29, 18, 30, tzinfo=bot.MOSCOW).timestamp())
        last = int(bot.datetime(2026, 11, 29, 20, 30, tzinfo=bot.MOSCOW).timestamp())
        overnight = int(bot.datetime(2026, 11, 30, 1, 30, tzinfo=bot.MOSCOW).timestamp())
        self.assertEqual(bot.compact_delivery(first, last), '29.11.2026 · 18:30–20:30')
        self.assertEqual(bot.compact_delivery(first, overnight), '29.11.2026 18:30 — 30.11.2026 01:30')

    def test_yandex_address_link_excludes_access_details(self):
        from urllib.parse import parse_qs, urlsplit
        import re
        for address in (
            'Москва, Тестовая улица, 20к1; Подъезд 3, код 1234, этаж 2, кв 47',
            'Москва, Тестовая улица, 20к1, кв. 47, домофон 1234',
            'Москва, Тестовая улица, 20к1\nэтаж 2',
        ):
            result = bot.format_map_address(address)
            url = re.search(r'href="([^"]+)"', result).group(1)
            parsed = urlsplit(url)
            self.assertEqual(parsed.netloc, 'yandex.ru')
            self.assertEqual(parse_qs(parsed.query)['text'], ['Москва, Тестовая улица, 20к1'])
            self.assertEqual(re.sub(r'</?a[^>]*>', '', result), address)
        self.assertEqual(bot.format_map_address(''), '')

    def test_map_link_does_not_replace_catalog_preview(self):
        item = order(status=2)
        item['address'] = 'Москва, Тестовая улица, 20'
        item['products'][0]['images'] = ['https://example.com/a.jpg']
        card = bot.format_order(item, 'КиТ')
        self.assertIn('https://yandex.ru/maps/?text=', card)
        self.assertEqual(bot.card_preview_options(card)['url'], 'https://example.com/a.jpg')
        item['products'][0].pop('images')
        self.assertEqual(bot.card_preview_options(bot.format_order(item, 'КиТ')), {'is_disabled': True})

    def test_compact_card_keeps_details_and_photo_links(self):
        item = order(status=2)
        item['products'][0]['images'] = ['https://example.com/a.jpg']
        item['products'].append({'name': 'Открытка', 'images': ['https://example.com/b.jpg']})
        item['shopAdditionalInfo'] = 'Фото клиента'
        item['message'] = 'Для мамы'
        card = bot.format_order(item, 'КиТ')
        self.assertIn('🏪 КиТ · <b>✅ Принят</b>', card)
        self.assertIn('Фото клиента', card)
        self.assertIn('Для мамы', card)
        self.assertIn('Фото товара</a> · <a href="https://example.com/b.jpg">2</a>', card)
        self.assertEqual(bot.card_preview_options(card)['url'], 'https://example.com/a.jpg')

    def test_preview_options_sent_and_no_photo_fallback(self):
        item = order()
        item['products'][0]['images'] = ['https://example.com/a.jpg']
        with mock.patch.object(bot, 'tg_call', return_value={'message_id': 13}) as api:
            bot.tg_send(55, bot.format_order(item, 'КиТ'))
            self.assertTrue(api.call_args.args[1]['link_preview_options']['prefer_small_media'])
            bot.tg_send(55, bot.format_order(order(), 'КиТ'))
            self.assertEqual(api.call_args.args[1]['link_preview_options'], {'is_disabled': True})

    def test_manual_photos_include_delivery_images(self):
        item = order(status=2)
        item['products'][0]['images'] = ['https://example.com/catalog.jpg']
        item['photoBeforeUrl'] = 'https://example.com/before.jpg'
        item['photoAfterUrl'] = 'https://example.com/after.jpg'
        self.assertEqual(len(bot.order_photos(item)), 1)
        self.assertEqual(len(bot.order_photos(item, include_delivery=True)), 3)

    def test_cleanup_48_hours_and_no_reappearance(self):
        self.add_existing(status=2, chat=55, mid=10)
        with mock.patch.object(bot.time, 'time', return_value=100000):
            bot.sync_shop_orders(1, {101: order(status=3)})
        with bot.db() as c:
            c.execute('UPDATE status_events SET delivered=1')
            c.execute("INSERT INTO order_messages(shop,oid,destination,mid,kind) VALUES(1,101,55,10,'text')")
        with mock.patch.object(bot, 'tg_call', return_value=True) as api:
            bot.cleanup_completed_orders(now=100000 + bot.COMPLETED_RETENTION - 1)
            api.assert_not_called()
            self.assertEqual(len(bot.stored_orders()), 1)
            bot.cleanup_completed_orders(now=100000 + bot.COMPLETED_RETENTION)
            api.assert_called_once_with('deleteMessage', {'chat_id': 55, 'message_id': 10})
            bot.cleanup_completed_orders(now=100000 + bot.COMPLETED_RETENTION + 60)
            self.assertEqual(api.call_count, 1)
        self.assertEqual(bot.stored_orders(), [])
        self.assertIsNone(bot.last_stored_order())
        bot.sync_shop_orders(1, {101: order(status=3)})
        self.assertEqual(bot.stored_orders(), [])
        bot.sync_shop_orders(1, {101: order(status=2)})
        self.assertEqual(len(bot.stored_orders()), 1)

    def test_cleanup_old_text_fallback(self):
        self.add_existing(status=3)
        with bot.db() as c:
            c.execute('UPDATE orders SET completed_at=1')
            c.execute("INSERT INTO order_messages(shop,oid,destination,mid,kind) VALUES(1,101,55,10,'text')")
        response = bot.requests.Response()
        response.status_code = 400
        response._content = b'{"description":"Bad Request: message can not be deleted"}'
        error = bot.requests.HTTPError(response=response)
        with mock.patch.object(bot, 'tg_call', side_effect=error), mock.patch.object(bot, 'tg_edit') as edit:
            bot.cleanup_completed_orders(now=bot.COMPLETED_RETENTION + 2)
        edit.assert_called_once_with(55, 10, '🏁 Заказ архивирован', reply_markup={'inline_keyboard': []})
        self.assertEqual(bot.stored_orders(), [])


if __name__ == '__main__':
    unittest.main()
