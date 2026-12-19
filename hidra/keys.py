"""Linux evdev keycodes -> USB HID keyboard usages (physical key positions)."""

EVDEV_TO_HID = {
    1: 0x29, 14: 0x2A, 15: 0x2B, 28: 0x28, 57: 0x2C, 58: 0x39,
    12: 0x2D, 13: 0x2E, 26: 0x2F, 27: 0x30, 43: 0x31, 39: 0x33, 40: 0x34,
    41: 0x35, 51: 0x36, 52: 0x37, 53: 0x38, 86: 0x64, 127: 0x65,
    99: 0x46, 70: 0x47, 119: 0x48, 110: 0x49, 102: 0x4A, 104: 0x4B,
    111: 0x4C, 107: 0x4D, 109: 0x4E, 106: 0x4F, 105: 0x50, 108: 0x51, 103: 0x52,
    69: 0x53, 98: 0x54, 55: 0x55, 74: 0x56, 78: 0x57, 96: 0x58,
    79: 0x59, 80: 0x5A, 81: 0x5B, 75: 0x5C, 76: 0x5D, 77: 0x5E,
    71: 0x5F, 72: 0x60, 73: 0x61, 82: 0x62, 83: 0x63,
}
# digits 1..9, 0
for i in range(9):
    EVDEV_TO_HID[2 + i] = 0x1E + i
EVDEV_TO_HID[11] = 0x27
# letters by evdev code
for code, letter in zip(
    [30, 48, 46, 32, 18, 33, 34, 35, 23, 36, 37, 38, 50, 49, 24, 25, 16, 19, 31, 20, 22, 47, 17, 45, 21, 44],
    "abcdefghijklmnopqrstuvwxyz",
):
    EVDEV_TO_HID[code] = 0x04 + ord(letter) - ord("a")
# F1..F10, F11, F12, F13..F24
for i in range(10):
    EVDEV_TO_HID[59 + i] = 0x3A + i
EVDEV_TO_HID[87] = 0x44
EVDEV_TO_HID[88] = 0x45
for i in range(12):
    EVDEV_TO_HID[183 + i] = 0x68 + i

HID_TO_EVDEV = {v: k for k, v in EVDEV_TO_HID.items()}

MODIFIER_EVDEV = {29, 42, 54, 56, 97, 100, 125, 126}
