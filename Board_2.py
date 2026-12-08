# MIRAGE OF THE SELF - Board 2: THE OASIS
# Feather RP2040 Prop-Maker + Prop-Maker FeatherWing
#
# 1. WAITING : Prop-Maker strip flows yellow/green, FeatherWing strip flows like blue water
# 2. Sensor 1 sees a person within 100 cm  -> mirage.mp3 plays ONCE
#    and the yellow/green strip turns OFF (blue water keeps flowing)
#    (sensor 2: a hand within 15 cm stops it early)
# 3. Song ends -> BOTH LED strips OFF + speaker OFF for 45 s
# 4. After 45 s the lights come back on:
#      person still within 100 cm of sensor 1 -> song plays again
#      nobody there                           -> wait (lights on) for a person
#
# Wiring:
#   Strip 1 : Prop-Maker green screw terminal
#   Strip 2 : Prop-Maker FeatherWing NeoPixel connector (data D5, power D10)
#   Speaker : Prop-Maker speaker terminal
#   Sensor 1: VCC 3V, GND, Trig A3, Echo A1
#   Sensor 2: VCC 3V, GND, Trig A2, Echo A0

import time
import board
import digitalio
import neopixel
import audiomp3
import audiobusio
import math

# ---------------- SETTINGS ----------------
STRIP1_PIXELS = 150
STRIP2_PIXELS = 143
BRIGHTNESS = 0.3
SPEED = 3                # how fast the colours flow (bigger = faster)

PERSON_CM = 100          # sensor 1: person this close -> start music
HAND_CM = 15             # sensor 2: hand this close -> lights + sound off
OFF_SECONDS = 45         # lights + speaker stay off this long after the song
SOUND_FILE = "mirage.mp3"
# ------------------------------------------

# Power: Prop-Maker terminal + speaker amp
power1 = digitalio.DigitalInOut(board.EXTERNAL_POWER)
power1.direction = digitalio.Direction.OUTPUT
power1.value = True

# Power: Prop-Maker FeatherWing
power2 = digitalio.DigitalInOut(board.D10)
power2.direction = digitalio.Direction.OUTPUT
power2.value = True
wing_pins = []
for pin in (board.D11, board.D12, board.D13):
    p = digitalio.DigitalInOut(pin)
    p.direction = digitalio.Direction.OUTPUT
    p.value = True
    wing_pins.append(p)

strip1 = neopixel.NeoPixel(board.EXTERNAL_NEOPIXELS, STRIP1_PIXELS,
                           brightness=BRIGHTNESS, auto_write=False)
strip2 = neopixel.NeoPixel(board.D5, STRIP2_PIXELS,
                           brightness=BRIGHTNESS, auto_write=False)

class Sonar:
    """Simple HC-SR04 reader that times the echo directly on a normal pin
    (no pulseio / PIO, so it can't clash with the audio or NeoPixels)."""

    def __init__(self, trig_pin, echo_pin):
        self.trig = digitalio.DigitalInOut(trig_pin)
        self.trig.direction = digitalio.Direction.OUTPUT
        self.trig.value = False
        self.echo = digitalio.DigitalInOut(echo_pin)
        self.echo.direction = digitalio.Direction.INPUT

    @property
    def distance(self):
        self.trig.value = True
        time.sleep(0.00001)
        self.trig.value = False
        # wait for the echo to start
        deadline = time.monotonic_ns() + 30_000_000      # 30 ms
        while not self.echo.value:
            if time.monotonic_ns() > deadline:
                raise RuntimeError("no echo")
        start = time.monotonic_ns()
        # wait for the echo to end
        deadline = start + 30_000_000
        while self.echo.value:
            if time.monotonic_ns() > deadline:
                raise RuntimeError("echo too long")
        us = (time.monotonic_ns() - start) / 1000
        return us * 0.0343 / 2


sonar1 = Sonar(board.A3, board.A1)   # Trig A3, Echo A1
sonar2 = Sonar(board.A2, board.A0)   # Trig A2, Echo A0


def self_test(sonar, name):
    ok = 0
    for _ in range(5):
        try:
            if sonar.distance <= 400:
                ok += 1
        except RuntimeError:
            pass
        time.sleep(0.06)
    if ok:
        print("CHECK  {}: OK ({}/5 readings)".format(name, ok))
    else:
        print("CHECK  {}: NOT ANSWERING - check its 3V, GND, Trig and Echo wires".format(name))


print("---- Sensor check ----")
self_test(sonar1, "Sensor 1 (person, Trig A3 / Echo A1)")
self_test(sonar2, "Sensor 2 (hand,   Trig A2 / Echo A0)")
print("----------------------")

# Audio is only switched on while the music plays, so it can't
# interfere with the ultrasonic sensors the rest of the time.
audio = None
mp3_file = open(SOUND_FILE, "rb")
decoder = audiomp3.MP3Decoder(mp3_file)


last_raw = ["", ""]


def distance(sonar, idx):
    """cm, or None if no valid reading. Also remembers the raw result for printing."""
    try:
        d = sonar.distance
        last_raw[idx] = "{:.0f}cm".format(d)
        return d if d <= 400 else None
    except RuntimeError as e:
        last_raw[idx] = "no echo"
        return None


def start_music():
    global audio
    if audio is None:
        audio = audiobusio.I2SOut(board.I2S_BIT_CLOCK, board.I2S_WORD_SELECT,
                                  board.I2S_DATA)
    mp3_file.seek(0)                        # start from the beginning
    decoder.file = mp3_file
    audio.play(decoder)


def stop_music():
    global audio
    if audio is not None:
        audio.stop()
        audio.deinit()
        audio = None


def music_playing():
    return audio is not None and audio.playing


# ---- Colours ----
# Strip 1 = Prop-Maker green screw terminal  -> flowing YELLOW <-> GREEN
YG_A = (255, 190, 0)         # yellow
YG_B = (0, 255, 30)          # green
YG_WAVE = 40                 # LEDs per yellow/green wave

# Strip 2 = Prop-Maker FeatherWing connector -> BLUE WATER flowing along the strip
WATER_DARK = (0, 5, 90)      # the water between the waves (dark blue)
WATER_LIGHT = (0, 190, 255)  # the bright crest of each wave (light blue)
WATER_WAVE = 20              # LEDs from one wave to the next (smaller = more waves)
WATER_SPEED = 3              # how fast the water flows compared with strip 1

# Pre-computed smooth wave (0..255) so the animation runs fast
WAVE = [int((math.sin(i / 256 * 2 * math.pi) + 1) * 127.5) for i in range(256)]
# Sharper wave: narrow bright crests -> you clearly see each wave travel
CREST = [w * w // 255 for w in WAVE]


def blend(c1, c2, t):
    """Mix colour c1 -> c2, t = 0..255"""
    return (c1[0] + (c2[0] - c1[0]) * t // 255,
            c1[1] + (c2[1] - c1[1]) * t // 255,
            c1[2] + (c2[2] - c1[2]) * t // 255)


def draw_rainbow(offset, strip1_on=True):
    # Strip 1: yellow <-> green flow (OFF while the song plays)
    if strip1_on:
        for i in range(STRIP1_PIXELS):
            t = WAVE[(i * 256 // YG_WAVE - offset) & 255]
            strip1[i] = blend(YG_A, YG_B, t)
    else:
        strip1.fill(0)
    # Strip 2: blue water - bright waves moving one after the other
    for i in range(STRIP2_PIXELS):
        t = CREST[(i * 256 // WATER_WAVE - offset * WATER_SPEED) & 255]
        strip2[i] = blend(WATER_DARK, WATER_LIGHT, t)
    strip1.show()
    strip2.show()


def lights_off():
    strip1.fill(0)
    strip2.fill(0)
    strip1.show()
    strip2.show()


WAITING, PLAYING, OFF = "WAITING", "PLAYING", "OFF"
state = WAITING
off_since = 0
person_hits = 0
hand_hits = 0
offset = 0
last_sensor = 0
last_draw = 0


def go_off(reason):
    global state, off_since
    print(">>> {} - LEDs OFF + speaker OFF for {} seconds".format(reason, OFF_SECONDS))
    stop_music()
    lights_off()
    state = OFF
    off_since = time.monotonic()


print("Mirage ready - waiting for a person within", PERSON_CM, "cm")

while True:
    now = time.monotonic()

    # ---- read the sensors 5 times a second
    if now - last_sensor > 0.2:
        last_sensor = now
        d1 = distance(sonar1, 0)
        time.sleep(0.01)
        d2 = distance(sonar2, 1)
        status = state
        if state == OFF:
            status += " ({}s left)".format(int(OFF_SECONDS - (now - off_since)))
        print("[{}] Sensor 1: {}  |  Sensor 2: {}".format(status, last_raw[0], last_raw[1]))

        person_hits = person_hits + 1 if (d1 is not None and d1 <= PERSON_CM) else 0
        hand_hits = hand_hits + 1 if (d2 is not None and d2 <= HAND_CM) else 0

        if state == WAITING and person_hits >= 2:
            print(">>> Person detected - playing", SOUND_FILE)
            start_music()
            state = PLAYING

        elif state == PLAYING and hand_hits >= 2:
            go_off("Hand detected")

        elif state == OFF and now - off_since >= OFF_SECONDS:
            print(">>> {} s over - lights ON".format(OFF_SECONDS))
            state = WAITING
            # if the person is still there, the WAITING check above starts
            # the song again on the next reading

    # ---- song finished -> everything off for OFF_SECONDS
    if state == PLAYING and not music_playing():
        go_off("Song finished")

    # ---- animate the strips (not while OFF)
    if state != OFF and now - last_draw > 0.03:
        last_draw = now
        draw_rainbow(offset, strip1_on=(state != PLAYING))   # yellow/green off while song plays
        offset = (offset + SPEED) & 255
