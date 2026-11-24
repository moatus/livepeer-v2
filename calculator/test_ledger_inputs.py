"""Malformed demo ledgers must fail before they can be reproduced."""
import copy
import json
from pathlib import Path
import unittest

from reference import Parameters, ledger, calculate


class LedgerInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        document = json.loads((Path(__file__).resolve().parent.parent /
                               'vectors/october-main-text-v1.json').read_text())
        cls.parameters = Parameters.from_strings(document['parameters'])
        cls.inputs = next(c['inputs'] for c in document['cases']
                          if c['id'] == 'ledger-replay')

    def reject(self, inputs, message):
        with self.assertRaisesRegex(ValueError, 'ledger input error.*' + message):
            ledger(inputs, self.parameters)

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
