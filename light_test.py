from game_engine.lighting_effects import DMX
import time

dmx = DMX()

print(dmx.get_devices())

print("zero")
dmx.set_all(
    red=0,
    green=0,
    blue=0,
    white=0,
    amber=0,
    uv=0,
    strobe=0,
    motor=0,
    auto=0,
)
dmx.send()
time.sleep(2)

print("red")
dmx.set_all(red=255)
dmx.send()
time.sleep(2)

print("green")
dmx.set_all(green=255)
dmx.send()
time.sleep(2)

print("blue")
dmx.set_all(blue=255)
dmx.send()
time.sleep(2)

print("white")
dmx.set_all(white=255)
dmx.send()
time.sleep(2)

print("uv")
dmx.set_all(uv=255)
dmx.send()
time.sleep(2)

print("amber")
dmx.set_all(amber=255)
dmx.send()
time.sleep(2)

print("strobe")
dmx.set_all(strobe=255)
dmx.send()
time.sleep(2)

print("motor")
dmx.set_all(motor=255)
dmx.send()
time.sleep(2)

print("zero")
dmx.set_all(red=0)
dmx.send()
dmx.send()
