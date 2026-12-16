"""Shortlist SDK examples for the configured board using the FPOC structure index."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'fpoc' / 'scripts'))
import inputs_sdk
from validate_artifact import read, validate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--find', nargs='+', required=True)
    parser.add_argument('--limit', type=int, default=8)
    args = parser.parse_args()
    config = validate(read('fpoc_config.json'), 'fpoc_config')
    board = config['target']['board']
    index = inputs_sdk.load_sdk_index('output')
    if not index or board not in index['boards']:
        parser.error('Index the selected SDK in phase 0 first')
    words = inputs_sdk.tokens(' '.join(args.find))
    hits = []
    for example in index['examples']:
        score, missed = inputs_sdk.example_score(example, words)
        if score and inputs_sdk.supports(index, example, board):
            hits.append((missed, -score, example['path']))
    for missed, score, path in sorted(hits)[:args.limit]:
        print(f'{path}  matched={len(words)-missed}/{len(words)}  score={-score}')
    return 0 if hits else 1


if __name__ == '__main__':
    sys.exit(main())
