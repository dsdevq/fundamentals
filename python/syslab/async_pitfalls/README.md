# Async Python pitfalls

Standard-library `asyncio` only. The fake I/O in [`fakeio.py`](fakeio.py), the five mistakes with
their fixes in [`pitfalls.py`](pitfalls.py), and the CPU-bound comparison in [`cpu.py`](cpu.py).
The package is `async_pitfalls`, not `asyncio`, so it never shadows the library it teaches.

## How it works

- A delay is a number of loop **ticks**: `await ticks(3)` yields to the event loop three times
  (`asyncio.sleep(0)`). Nothing sleeps, so every run gives the same ordering and counts, and
  tests never assert wall time. Where a real clock is unavoidable (the blocking read's cap, a
  0.01s timeout) the assertion is still a count.
- `FakeBackend(capacity, latency)` serves at most `capacity` calls at once and raises `Overloaded`
  for the rest; it records `served`, `rejected` and `peak`.
- `BlockingDevice.read()` is a synchronous call that holds its thread. It stands for `requests`,
  a database driver without async support, or any `time.sleep`.
- Each function in `pitfalls.py` runs its own loop with `asyncio.run` and returns counts: the
  failing side takes a flag (`offload=False`, `awaited=False`, `bounded=False`, `cancel=False`,
  `swallow=True`) and the fixed side is the same code with the flag flipped.
- This is the model for learning goals B0 and B2: coroutines are objects that run only when
  awaited or scheduled; one loop thread runs one task at a time and switches only at an `await`;
  concurrency is overlapping waits, not parallel CPU.

## Failure modes

| Mode | What happens |
|---|---|
| Blocked loop | A synchronous call inside a coroutine holds the only loop thread. Every other task, timer and request waits, including health checks, and the process looks hung. `asyncio.to_thread` (or an async driver) moves the wait off the loop. |
| Lost await | `save(x)` without `await` builds a coroutine object and drops it. The body never runs and the only trace is a `RuntimeWarning: coroutine ... was never awaited`, printed when the object is garbage collected. `create_task` without keeping the task has a sibling bug: the task can be collected mid-run. |
| No backpressure | `gather` over a thousand calls starts them all at once. A backend with a capacity refuses the excess, or falls over; a retry then multiplies the load. A semaphore bounds how many are in flight. |
| Timeout without cancel | `asyncio.wait(..., timeout=)` only stops waiting: the task keeps running, holding its connection and doing work for a caller who left. `asyncio.wait_for` and `asyncio.timeout()` cancel it. |
| Swallowed `CancelledError` | Cancellation is an exception raised at the task's `await`. `except CancelledError: pass` (or a bare `except:` / `except BaseException`) eats it, and the task loops on. Shutdown waits forever or is killed, and cleanup never runs. |
| CPU work on threads | A thread running pure-Python CPU work holds the GIL, so four threads take about as long as one. Processes each have a GIL and use the cores. See the benchmark. |

## Trade-offs

- **`to_thread` vs an async client**: `to_thread` is a one-line fix and works for any blocking
  library, at the price of a thread per concurrent call (the default pool is small, so it is
  its own bound) and a context switch. A native async client costs nothing per wait.
- **Semaphore vs a queue with workers**: a semaphore bounds in-flight calls but still creates a
  task per item up front (1000 tasks waiting). A fixed pool of workers pulling from a queue
  bounds tasks too, and gives a place to put a size limit that pushes back on the producer.
- **`gather` vs `TaskGroup`**: `gather` returns when all finish, or raises the first error and
  leaves the others running unless you cancel them; `return_exceptions=True` collects errors as
  values. `TaskGroup` (3.11+) cancels the siblings when one fails and raises an `ExceptionGroup`,
  which `except*` handles. Prefer it when the tasks belong together.
- **Cancel, then wait**: `task.cancel()` only asks. The task is done once it has run its
  `finally` blocks, so shutdown is cancel, then `await` the tasks (or `gather` them). Catching
  `CancelledError` is fine for cleanup if it is re-raised.
- **Threads vs processes vs async**: async for many waiting I/O calls, threads for blocking
  libraries and I/O, processes for CPU. On a free-threaded build (3.13t and later, GIL off)
  threads can run Python code in parallel too, at a cost to single-thread speed and with
  libraries that may not yet support it; `benchmarks/bench_gil.py` says which build it ran on.

## FastAPI and the lifecycle

FastAPI runs `async def` endpoints on the loop and plain `def` endpoints in a thread pool, so a
blocking call in an `async def` endpoint is the blocked-loop switch with real users behind it.
Startup and shutdown live in the `lifespan` context manager: background tasks started there must be
cancelled and awaited on exit, which is the swallowed-cancel switch's shutdown; a swallowed
cancel is a server that hangs on SIGTERM until the platform kills it. This lab does not install
FastAPI (standard library only), so the lifecycle is only described here.

## Testing async code

`asyncio.run(main())` inside an ordinary test is enough; no plugin is needed. Control time with
ticks or events, never `sleep` for real, and assert counts and ordering. Warnings are errors in
this repository, so a test that wants the never-awaited `RuntimeWarning` captures it with
`warnings.catch_warnings(record=True)` and `simplefilter("always")` on purpose.

## Failure switches

`python demos/async_demo.py --switch NAME`. Each switch prints the failing side, then the fixed
side.

Predict first: each row gives the command and the question. Run it, then open the answer, which
names the test that pins the behaviour. `tests/test_demos.py` fails if a demo drifts from the
outcome quoted here.

| Run | Predict | Answer |
|---|---|---|
| `--switch blocked-loop` | A heartbeat task ticks while a blocking read runs: how many heartbeats run during the read when it is called on the loop, and when it goes through `asyncio.to_thread`? | <details><summary>outcome, test</summary>0 on the loop; 3 or more in <code>to_thread</code> (the heartbeat releases the device after 3, so the count varies a little). Pinned by <code>tests/test_async_pitfalls.py::test_a_blocking_call_on_the_loop_stops_every_other_task_until_it_returns</code>.</details> |
| `--switch lost-await` | A handler calls `save(...)` once: how many items are stored without `await`, and with it? What does Python say? | <details><summary>outcome, test</summary>0 without; 1 with. The only sign is <code>coroutine 'save' was never awaited</code>. Pinned by <code>tests/test_async_pitfalls.py::test_a_coroutine_called_without_await_never_runs_and_python_warns</code>.</details> |
| `--switch no-backpressure` | 1000 calls through `gather` at a backend that serves 50 at once: how many are refused with no semaphore, and with `Semaphore(50)`? | <details><summary>outcome, test</summary>950 refused (50 served) without; 0 refused, all 1000 served, never more than 50 at once with it. Pinned by <code>tests/test_async_pitfalls.py::test_gather_without_a_semaphore_floods_a_backend_that_a_bounded_one_protects</code>.</details> |
| `--switch timeout-leak` | A caller gives up on a job after a timeout, then 5 ticks pass: how many more steps does the job take with `asyncio.wait(timeout=)`, and with `asyncio.wait_for`? | <details><summary>outcome, test</summary>About 5 (it never stopped) with <code>wait</code>; 0 with <code>wait_for</code>, which cancelled it. Pinned by <code>tests/test_async_pitfalls.py::test_a_timeout_that_does_not_cancel_leaves_the_job_running</code>.</details> |
| `--switch swallowed-cancel` | Three workers are cancelled and given 5 ticks: how many are still alive when each swallows `CancelledError`, and when each re-raises it? | <details><summary>outcome, test</summary>3 of 3 alive when swallowed; 0 when re-raised, though both logged the cancellation. Pinned by <code>tests/test_async_pitfalls.py::test_a_swallowed_cancelled_error_keeps_every_task_alive_past_shutdown</code>.</details> |

The CPU-bound switch is a benchmark, not a demo, because it measures speed:
`python benchmarks/bench_gil.py` runs the same four pure-Python jobs sequentially, on threads and
on processes (spawned, so it also pays process start-up) and prints the seconds and the speedup
over sequential. Expect threads at or below 1x and processes above it when the machine has cores
to spare; the numbers depend on the machine, so compare the rows. On a free-threaded build the
header says the GIL is off and threads should speed up too. `tests/test_async_pitfalls.py` only
pins that the three runs compute the same answer.

## Questions to be able to answer

What does `await` actually do, and where can the loop switch tasks? Why does a `time.sleep` in a
coroutine freeze a whole server, and how would you find the call that did it? What is the
difference between `gather`, `wait`, `wait_for` and `TaskGroup` when one task fails or times out?
How do you bound concurrency, and where does the bound belong: client, queue or server? What
happens to a task when it is cancelled, and what must shutdown wait for? Why is `except Exception`
safe around an `await` and a bare `except` not? When do threads help in Python, when do processes,
and what changes on a free-threaded build? How does a FastAPI `async def` endpoint differ from a
`def` one?
