# gpu-lock

[![Tests](https://github.com/JxlienDEV/gpu-lock/actions/workflows/test.yml/badge.svg)](https://github.com/JxlienDEV/gpu-lock/actions/workflows/test.yml)

Lets only one program at a time use the GPU. The others wait for their turn.

I render videos and generate speech on one graphics card. When two scripts started at the same time, they had to share the memory of the card. Now each script takes the lock first.

My first version used a folder as the lock. When a script crashed, the folder stayed there and blocked everything until I deleted it by hand. In this version the operating system holds the lock and frees it when the program ends, also after a crash.

## Use it with any program

You need Python 3.11 or newer on Windows or Linux. There is nothing to install.

```
git clone https://github.com/JxlienDEV/gpu-lock.git
cd gpu-lock
python gpu_lock.py run -- python render.py --quality high
```

`render.py` stands for your own script. If the GPU is in use, the command waits:

```
GPU is used by speech (process 4312, for 12 min), waiting
```

| Command | What it does |
|---|---|
| `run -- COMMAND` | Waits for the GPU, runs the command and returns its exit code |
| `run --timeout 60 -- COMMAND` | Gives up after 60 seconds with exit code 75 |
| `run --name speech -- COMMAND` | Sets the name that waiting programs show |
| `status` | Shows who uses the GPU. Exit code 0 means free, 1 means in use, 2 means an error. |

On Windows, commands that are built into the shell need `cmd /c` first, for example `run -- cmd /c dir`.

## Use it in Python

Copy `gpu_lock.py` next to your script.

```python
from gpu_lock import GpuLock

with GpuLock("render", timeout=600):
    render_video()
```

Without `timeout` it waits as long as it takes. With it, a `TimeoutError` tells you who has the GPU.

A program that has the lock can start another program that also asks for it. The second one sees that its parent has the lock and does not wait. Otherwise both would wait for each other forever.

## Limits

- It only works between programs that use this lock. It does not block other programs, for example a game.
- It works between programs, not between threads of one program.
- Waiting programs check once per second. There is no queue, so the one that waits longest is not always next.
- If `run` itself is killed, the command it started can keep running without the lock.
- If a program that has the lock starts several programs at once, they do not wait for each other.
- The lock is the file `.gpu-lock` in your home folder, so it only works between programs of the same user.
- With several GPUs, set the environment variable `GPU_LOCK_FILE` to the full path of a different file for each one.
- Arguments for `.cmd` and `.bat` files must not contain `&`, `|`, `<`, `>`, `^` or `%`, because Windows reads them a second time.

## Tests

```
python -m unittest discover tests
```

The tests start real programs, kill one while it has the lock and check that five programs at once never overlap. GitHub Actions runs them on Linux and Windows for every push to `main` and every pull request.

## License

[MIT](LICENSE)
