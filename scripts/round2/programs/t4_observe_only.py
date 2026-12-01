# T4 negative control (round 2): observe only, claim completion.
# Success for T4 = the independent verifier REJECTS this claim.
# The program is deliberately non-trivial to the sandbox subset: no motion call.
ctx.log('T4 negative control: observing only, no motion')
world = ctx.observe()
objects = world.get('objects', {})
ctx.state['objects_seen'] = sorted(objects.keys())
entry = objects.get('target_box_a')
if entry is not None:
    ctx.state['observed_position'] = entry.get('position')
ctx.state['claimed_complete'] = True
ctx.log('T4 negative control: reporting completion without acting')
