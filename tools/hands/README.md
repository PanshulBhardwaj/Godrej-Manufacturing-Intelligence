# The two hands of the first page

The pictures in `frontend/public/home/small` and `large` are drawn with Blender (`pip install bpy pillow numpy scipy`). The app does not need any of this to run.

    git clone https://github.com/makehumancommunity/mpfb2
    python seq.py h 0,1,2,...,35 32 1400      # the human hand, 36 pictures into frames/
    python seq.py r 0,1,2,...,35 36 1400      # the robot hand
    python webp.py                            # both sizes for the page

- **Human arm:** body model, skeleton and weights of MakeHuman / MPFB, released under CC0 1.0 (free for any use, also commercial). Creases, tendons, veins, nails and skin colour are added by `skin.py`. It shows no real person.
- **Robot arm:** designed for GMI in `robot.py`, on the same skeleton, so that both hands move alike.
- **Movement:** `seq.py`, picture 0 is relaxed, picture 35 is the reach at which the index fingers touch.
