"""Consistent PF9 samples for sequential reads from a running QEMU guest."""


def read_stable(read_values, addresses, odr, moder, *, max_attempts=4):
    """Bracket the snapshot with the firmware counter and GPIO latch.

    read_values must return one value per requested address, in order, including
    duplicates. Reject a partial transition and retry the entire measurement.
    Never splice a pin level or guest tick from one attempt into another.
    """
    counter = addresses['transitions']
    tick = addresses['rt_tick']
    rest = [addr for name, addr in addresses.items() if name not in ('transitions', 'rt_tick')]
    request = [counter, odr, tick, moder, *rest, odr, counter]
    for retries in range(max_attempts):
        values = read_values(request)
        if len(values) != len(request):
            raise RuntimeError('Incomplete QEMU monitor response.')
        if values[0] != values[-1] or ((values[1] ^ values[-2]) & (1 << 9)):
            continue
        return dict(zip(request, values)), retries
    raise RuntimeError('PF9 changed during every monitor read. Capture again or reduce the guest load.')


def counts_agree(samples):
    """Each flip inverts the pin. This check also works across even numbers of missed edges."""
    return all(b['flips'] >= a['flips'] and
               (b['flips'] - a['flips']) % 2 == (a['pf9'] ^ b['pf9'])
               for a, b in zip(samples, samples[1:]))
