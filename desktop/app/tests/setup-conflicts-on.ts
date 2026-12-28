// The app ships with the Conflicts feature switched OFF (src/lib/features.ts). The existing tests
// describe that feature, so they run with the switch ON; tests/hide-conflicts.test.ts turns it off.
import { setConflictsShown } from "../src/lib/features";

setConflictsShown(true);
