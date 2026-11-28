"""Malformed demo ledgers must fail before they can be reproduced."""
from dataclasses import replace
import copy
import json
from pathlib import Path
import unittest

from reference import Parameters, ledger, calculate, Ledger


class LedgerInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        document = json.loads((Path(__file__).resolve().parent.parent /
                               'vectors/october-main-text-v1.json').read_text())
        cls.parameters = Parameters.from_strings(document['parameters'])
        cls.inputs = next(c['inputs'] for c in document['cases']
                          if c['id'] == 'ledger-replay')

    def test_listing_order_and_refusals(self):
        from check_vectors import decimal_strings
        document = json.loads((Path(__file__).resolve().parent.parent /
                               'vectors/october-main-text-v9.json').read_text())
        for case in document['cases']:
            if case['id'] in ('ledger-listing', 'ledger-listing-clear', 'ledger-listing-refused'):
                with self.subTest(case=case['id']):
                    self.assertEqual(decimal_strings(ledger(case['inputs'], self.parameters)),
                                     case['expected'])

    def test_bond_read(self):
        doc = json.loads((Path(__file__).resolve().parent.parent /
                          'vectors/october-main-text-v8.json').read_text())
        steps = next(c['inputs']['steps'] for c in doc['cases'] if c['id'] == 'ledger-stake')
        replay = Ledger({}, self.parameters)
        for step in steps[:9]:
            replay.apply(step)
        sent = int(steps[8]['amount_wei'])
        expected = {'staying_wei': int(steps[4]['amount_wei']) - sent}
        self.assertEqual(replay.bond('H', 'P'), expected)

    def test_part_read(self):
        doc = json.loads((Path(__file__).resolve().parent.parent /
                          'vectors/october-main-text-v8.json').read_text())
        case = next(c for c in doc['cases'] if c['id'] == 'ledger-cycle')
        replay = Ledger({}, self.parameters)
        self.assertIsNone(replay.part('D', 'N', 2))
        for step in case['inputs']['steps'][:29]:
            replay.apply(step)
        amount = int(case['expected']['lpt_wei']['D'])
        self.assertEqual(replay.part('D', 'N', 2), {'amount_wei': amount, 'withdrawn': False})
        self.assertEqual(replay.part('D', 'N', '2'), replay.part('D', 'N', 2))
        before = replay.result()
        for step in case['inputs']['steps'][29:32]:
            replay.apply(step)
        self.assertEqual(replay.part('D', 'N', 2), {'amount_wei': amount, 'withdrawn': True})
        self.assertEqual(replay.result()['lpt_wei']['D'] - before['lpt_wei']['D'], amount)

    def reject(self, inputs, message):
        with self.assertRaisesRegex(ValueError, 'ledger input error.*' + message):
            ledger(inputs, self.parameters)

    def bought_case(self):
        document = json.loads((Path(__file__).resolve().parent.parent /
                               'vectors/october-main-text-v8.json').read_text())
        case = next(c for c in document['cases'] if c['id'] == 'ledger-bought-edges')
        return copy.deepcopy(case['inputs']), replace(
            Parameters.from_strings(document['parameters']), bought_rewards=True)

    def test_burn_without_buy_is_not_listed_and_only_runs_once(self):
        inputs, parameters = self.bought_case()
        before = ledger(inputs, parameters)
        # The registration round has no buy; the last burn's round is late enough.
        earned = inputs['steps'][0]['round']
        last = inputs['steps'][-1]
        first = dict(last, step=str(int(last['step']) + 1), earned_round=earned)
        second = dict(first, step=str(int(first['step']) + 1))
        inputs['steps'].extend([first, second])
        after = ledger(inputs, parameters)
        self.assertEqual(after['bought_wei'], before['bought_wei'])
        self.assertEqual(after['lpt_supply_wei'], before['lpt_supply_wei'])
        self.assertEqual(after['lpt_wei'], before['lpt_wei'])
        self.assertEqual(after['refused'], before['refused'] + [
            dict(step=second['step'], code='ALREADY_CLAIMED')])

    def test_buy_requires_supply(self):
        inputs, parameters = self.bought_case()
        del inputs['lpt_supply_wei']
        with self.assertRaisesRegex(ValueError, 'ledger input error.*buy requires lpt_supply_wei'):
            ledger(inputs, parameters)

    def test_fee_split_extra_key(self):
        document = json.loads((Path(__file__).resolve().parent.parent /
                               'vectors/october-main-text-v7.json').read_text())
        case = next(c for c in document['cases'] if c['kind'] == 'fee-split')
        inputs = dict(case['inputs'], extra=True)
        with self.assertRaisesRegex(ValueError, 'fee-split input keys'):
            calculate('fee-split', inputs, Parameters.from_strings(document['parameters']), {})

    def test_refused_redemptions_list_zero_fee_pots(self):
        document = json.loads((Path(__file__).resolve().parent.parent /
                               'vectors/october-main-text-v7.json').read_text())
        for case in document['cases']:
            if case['id'] not in ('ledger-expired', 'ledger-unregistered'):
                continue
            with self.subTest(case=case['id']):
                inputs = copy.deepcopy(case['inputs'])
                last = inputs['steps'][-1]
                inputs['steps'].append(dict(
                    step=str(int(last['step']) + 1), round=last['round'],
                    action='set_fee_share', node=last['node'],
                    kept_millionths=document['parameters']['default_fee_share_millionths']))
                result = ledger(inputs, Parameters.from_strings(document['parameters']))
                expected = {r: {n: 0 for n in nodes}
                            for r, nodes in case['expected']['fees_micro_usdc'].items()}
                self.assertEqual(result['fee_pots_micro_usdc'], expected)

    def test_release_requires_registered_node(self):
        document = json.loads((Path(__file__).resolve().parent.parent /
                               'vectors/october-main-text-v7.json').read_text())
        case = next(c for c in document['cases'] if c['id'] == 'ledger-fee-no-stake')
        step = next(s for s in case['inputs']['steps'] if s['action'] == 'release_fee_pots')
        self.reject({'steps': [copy.deepcopy(step)]}, 'release requires a registered node')

    def test_round_decreases(self):
        inputs = copy.deepcopy(self.inputs)
        inputs['steps'][1]['round'] = '1'
        self.reject(inputs, 'round decreases')

    def test_ticket_details_change(self):
        for field, value in [('payer', 'Q'), ('node', 'M'),
                             ('face_micro_usdc', '10002'), ('created_round', '1')]:
            with self.subTest(field=field):
                inputs = copy.deepcopy(self.inputs)
                inputs['steps'][-1][field] = value
                self.reject(inputs, 'ticket details changed')

    def test_refused_ticket_details_change(self):
        inputs = copy.deepcopy(self.inputs)
        inputs['steps'][1]['deposit_micro_usdc'] = '0'
        inputs['steps'][-1]['face_micro_usdc'] = '10002'
        self.reject(inputs, 'ticket details changed')

    def test_observe_requires_node(self):
        for node in [{}, {'node': None}, {'node': ''}]:
            with self.subTest(node=node):
                inputs = copy.deepcopy(self.inputs)
                inputs['steps'].append(dict(step='5', round='2', action='observe',
                                            payer='P', **node))
                self.reject(inputs, 'observe requires a node')

    def test_bond_requires_owned_lpt(self):
        with self.assertRaisesRegex(ValueError, 'bond exceeds holder LPT'):
            ledger({'steps': [
                dict(step='1', round='1', action='register', node='N'),
                dict(step='2', round='1', action='bond', node='N', holder='H', amount_wei='1')
            ]}, self.parameters)

    def test_unordered_withdrawal(self):
        for action in ('withdraw_parts', 'withdraw_validator_parts'):
            with self.subTest(action=action):
                self.reject({'steps': [dict(step='1', round='3', action=action,
                             holder='H', node='N', rounds=['1', '1'])]},
                            'R-24 does not order')

    def test_zero_claim_has_no_minted_round(self):
        result = ledger({'steps': [
            dict(step='1', round='1', action='register', node='N'),
            dict(step='2', round='9', action='claim', node='N', caller='N',
                 earned_round='1', score='0')]}, self.parameters)
        self.assertEqual(result['minted_for_round_wei'], {})


if __name__ == '__main__':
    unittest.main()
