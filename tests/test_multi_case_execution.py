import csv
from pathlib import Path
from unittest.mock import patch

import pytest

from log_parser import parse_log_directory
from main import parse_case_indices
from test_designer import TestCase as Case, TestDesigner as Designer


def test_case_index_selection():
    assert parse_case_indices('', 4) == [1, 2, 3, 4]
    assert parse_case_indices('3,1-2,3', 4) == [3, 1, 2]
    for text in ('0', '5', '3-1', '1,,2', '1;2'):
        with pytest.raises(ValueError):
            parse_case_indices(text, 4)


def test_selected_cases_keep_original_log_numbers():
    designer = Designer()
    for number in range(1, 4):
        designer.test_cases.append(Case(number * 100, 50, 10, 5, 2, 2, .9, 1))
    script, _ = designer.generate_shell_script(['cmd1', 'cmd2', 'cmd3'], [1, 3])
    assert 'cmd1 2>&1' in script
    assert 'cmd3 2>&1' in script
    assert 'cmd2 2>&1' not in script
    assert 'test_1_100_50.log' in script
    assert 'test_3_300_50.log' in script


def test_each_parsed_log_gets_own_csv(tmp_path):
    for name in ('test_1_100_50.log', 'test_3_300_50.log'):
        (tmp_path / name).write_text('fixture', encoding='utf-8')
    def parsed(path):
        return {'input_len': int(Path(path).name.split('_')[2]), 'TTFT_avg': 12}
    combined = tmp_path / 'results.csv'
    with patch('log_parser.parse_single_log', side_effect=parsed):
        rows = parse_log_directory(str(tmp_path), str(combined))
    assert len(rows) == 2
    for number in (1, 3):
        with (tmp_path / f'test_{number}_{number * 100}_50.csv').open(
                newline='', encoding='utf-8') as f:
            individual = list(csv.DictReader(f))
        assert len(individual) == 1
        assert individual[0]['input_len'] == str(number * 100)
    with combined.open(newline='', encoding='utf-8') as f:
        assert len(list(csv.DictReader(f))) == 2
