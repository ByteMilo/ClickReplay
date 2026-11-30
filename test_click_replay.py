import unittest

from click_replay import normalize_reference_lines, reference_lines_for_monitor


class ReferenceLineTests(unittest.TestCase):
    def test_normalizes_persisted_guides_and_keeps_negative_coordinates(self):
        guides = normalize_reference_lines([
            {"orientation": "vertical", "position": "-200"},
            {"orientation": "horizontal", "position": 480},
            {"orientation": "vertical", "position": -200},
            {"orientation": "diagonal", "position": 4},
            {"orientation": "horizontal", "position": True},
        ])
        self.assertEqual(guides, [
            {"orientation": "vertical", "position": -200},
            {"orientation": "horizontal", "position": 480},
        ])

    def test_clips_guides_to_each_monitor_using_virtual_desktop_coordinates(self):
        guides = [
            {"orientation": "vertical", "position": -120},
            {"orientation": "vertical", "position": 800},
            {"orientation": "horizontal", "position": 300},
        ]
        left_monitor = (-1920, 0, 0, 1080)
        primary_monitor = (0, 0, 1920, 1080)
        self.assertEqual(reference_lines_for_monitor(guides, left_monitor), [
            ("vertical", 1800), ("horizontal", 300),
        ])
        self.assertEqual(reference_lines_for_monitor(guides, primary_monitor), [
            ("vertical", 800), ("horizontal", 300),
        ])


if __name__ == "__main__":
    unittest.main()
