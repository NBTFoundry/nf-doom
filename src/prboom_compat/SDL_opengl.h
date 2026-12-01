// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef NBT_SDL_OPENGL_H
#define NBT_SDL_OPENGL_H
#include "nbt/gles2/gles2_compat.h"

#ifdef __cplusplus
extern "C" {
#endif
void doom_glEnable(GLenum cap);
void doom_glDisable(GLenum cap);
void doom_glBlendFunc(GLenum source, GLenum dest);
#ifdef __cplusplus
}
#endif

#undef glEnable
#undef glDisable
#define glEnable doom_glEnable
#define glDisable doom_glDisable
#define glBlendFunc doom_glBlendFunc
#endif
