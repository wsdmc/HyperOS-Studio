"""Adapt the inherited synthetic guest fixture to the native11 required bootstrap record. No production path is modified."""
from pathlib import Path
def apply(path):
    t=path.read_text()
    insert="    def seed(self, *, privacy_succeeded=False, all_before_policy=False):"
    helper="""    def write_bootstrap_security_report(self):
        # The synthetic bootstrap never calls pipeline_adapter. Supply its owned result
        # so migration tests exercise the production worker's required report transport.
        target = '2026-11-01'
        before = {'system': '2026-09-01', 'product': '2026-10-05', 'vendor': target}
        guest.atomic_json(self.work / 'records/entry/security-patch.json', {
            'schema': 1, 'status': 'applied', 'project': str(self.work / 'project'),
            'target': target, 'partitions': {p: {'before': d, 'after': target} for p, d in before.items()}})

"""
    for old,new in [
        (insert,helper+insert),
        ("        guest.atomic_json(self.work / 'guest-state.json', state)\n        return state",
         "        guest.atomic_json(self.work / 'guest-state.json', state)\n        self.write_bootstrap_security_report()\n        return state"),
        ("                self.commands.append((action, name, attempt))\n                if name == 'dolby':",
         "                self.commands.append((action, name, attempt))\n                if action == 'bootstrap':\n                    fixture.write_bootstrap_security_report()\n                if name == 'dolby':")]:
        if t.count(old)!=1:raise ValueError('unexpected fixture anchor '+old)
        t=t.replace(old,new)
    path.write_text(t)
if __name__=='__main__':
    import sys;apply(Path(sys.argv[1]))
