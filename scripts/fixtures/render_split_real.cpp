/* MS_RENDER_SPLIT: the header with the clocks of the host, as the C++ call
 * sites see it. The check compiles it (C++17) and does not link it. */
#include "main_split.h"

int render_split_real_part(void) {
    const MainSplitPart main_split_part(MS_PART_BINDAUTO);
    return main_split_part.token;
}
