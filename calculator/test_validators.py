"""Membership continuity at round boundaries (R-11 and R-13)."""
import json
import random
from validators_rescan import validators as rescanning_validators
from pathlib import Path
import unittest

from reference import Parameters, validators


class ValidatorContinuity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = json.loads((Path(__file__).resolve().parent.parent /
            'vectors/october-main-text-v2.json').read_text())
        cls.parameters = Parameters.from_strings(cls.document['parameters'])

    def test_generated_history_matches_rescan(self):
        rng = random.Random(813)
        for trial in range(300):
            stakes = [dict(from_round=str(rng.randrange(35)), stake_wei={
                n: str(rng.randrange(5)) for n in 'ABCDE' if rng.randrange(2)})
                for _ in range(rng.randrange(60))]
            steps, r = [], 0
            for i in range(rng.randrange(100)):
                r += rng.randrange(3)
                steps.append(dict(step=str(i), round=str(r), node=rng.choice('ABCDE'),
                    action=rng.choice(['opt_in', 'opt_out', 'seat', 'unseat', 'vote', 'observe']),
                    target=rng.choice('XY'), score=str(rng.choice([0, 500000, 1000000, 1000001]))))
            inputs = dict(stakes=stakes, steps=steps)
            self.assertEqual(validators(inputs, self.parameters), rescanning_validators(inputs, self.parameters))

    def test_unused_stakes_and_invalid_inputs_match_original(self):
        observe = dict(step='1', round='1', action='observe', target='X')
        cases = [
            dict(steps=[]),
            dict(steps=[], stakes=[dict(from_round='bad')]),
            dict(steps=[observe], stakes=[dict(from_round='2', stake_wei={'A': 'bad'})]),
            dict(steps=[observe], stakes=[dict(from_round='1', stake_wei={'A': 'bad'})]),
            dict(steps=[observe], stakes=[dict(from_round='bad')]),
            dict(steps=[observe, dict(observe, round='0')], stakes=[]),
        ]
        def outcome(function, inputs):
            try:
                return function(inputs, self.parameters)
            except (ValueError, KeyError) as error:
                return type(error), str(error)
        for inputs in cases:
            self.assertEqual(outcome(validators, inputs), outcome(rescanning_validators, inputs))

    def test_later_same_round_stake_entry_wins(self):
        for amounts, members in [(('0', '10'), ['A']), (('10', '0'), [])]:
            with self.subTest(amounts=amounts):
                result = validators(dict(stakes=[
                    dict(from_round='1', stake_wei={'A': amount}) for amount in amounts],
                    steps=[dict(step='1', round='1', action='opt_in', node='A'),
                           dict(step='2', round='2', action='observe', target='X')]),
                    self.parameters)
                self.assertEqual(result, dict(observed=[dict(step='2', members=members,
                                                            score=1000000)], refused=[]))

    def test_stake_entries_sort_by_numeric_round(self):
        result = validators(dict(stakes=[
            dict(from_round='10', stake_wei={'A': '10'}),
            dict(from_round='2', stake_wei={'A': '0'})],
            steps=[dict(step='1', round='10', action='opt_in', node='A'),
                   dict(step='2', round='11', action='observe', target='X')]),
            self.parameters)
        self.assertEqual(result, dict(observed=[dict(step='2', members=['A'],
                                                    score=1000000)], refused=[]))

    def test_stake_value_is_read_only_when_its_round_arrives(self):
        inputs = dict(stakes=[dict(from_round='2', stake_wei={'A': 'bad'})],
                      steps=[dict(step='1', round='1', action='observe', target='X')])
        self.assertEqual(validators(inputs, self.parameters), dict(
            observed=[dict(step='1', members=[], score=1000000)], refused=[]))
        inputs['steps'].append(dict(step='2', round='2', action='observe', target='X'))
        with self.assertRaises(ValueError):
            validators(inputs, self.parameters)

    def test_returns_preserve_votes_and_seating_order(self):
        for case in self.document['cases']:
            if case['id'].startswith('validators-return-'):
                with self.subTest(case=case['id']):
                    result = validators(case['inputs'], self.parameters)
                    for observation in result['observed']:
                        observation['score'] = str(observation['score'])
                    self.assertEqual(result, case['expected'])

    def test_absent_round_resets_seating_order(self):
        steps = []
        def add(round, action, node=None):
            steps.append(dict(step=str(len(steps)+1), round=str(round),
                              action=action, node=node, target='X'))
        for node in 'ABC':
            add(5, 'opt_in', node)
        add(6, 'opt_out', 'A')
        add(7, 'opt_in', 'A')
        add(8, 'opt_in', 'E')
        add(9, 'observe')
        result = validators(dict(stakes=[dict(from_round='5', stake_wei={
            'A': '2000', 'B': '2000', 'C': '3000', 'E': '2001'})],
            steps=steps), self.parameters)
        self.assertEqual(result['observed'][0]['members'], ['B', 'C', 'E'])


if __name__ == '__main__':
    unittest.main()
