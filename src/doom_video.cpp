// SPDX-License-Identifier: GPL-2.0-or-later
#include "doom_video.hpp"

#include <stdio.h>
#include <string.h>

#include "nbt/app/clock.hpp"
#include "nbt/app/log.hpp"
#include "nbt/gles2/gles2_compat.h"

namespace nbt_doom {

namespace {

float brightness_to_gamma(int b) {
  static const float kTable[5] = {0.85f, 1.0f, 1.15f, 1.32f, 1.50f};
  if (b < 0) b = 0;
  if (b > 4) b = 4;
  return kTable[b];
}

}  // namespace

void compute_logical_resolution(int win_w, int win_h, int* out_w, int* out_h) {
  if (win_w <= 0 || win_h <= 0) {
    *out_w = 640;
    *out_h = 480;
    return;
  }
  int w = win_w;
  int h = win_h;
  if (h < 200) {
    h = 200;
    w = (h * win_w) / win_h;
  }
  if (w < 320) w = 320;
  w &= ~3;
  h &= ~1;
  *out_w = w;
  *out_h = h;
}

DoomVideo::DoomVideo()
    : batch_ready_(false),
      cpu_(false),
      show_fps_(false),
      log_w_(640),
      log_h_(480),
      frames_(0),
      fps_(0),
      fps_since_ms_(0),
      notice_until_ms_(0) {
  notice_[0] = fps_text_[0] = '\0';
  page_.backdrop = nbt::ui::kBackdropNone;
}

void DoomVideo::notice(nbt::ui::kit::TextId id, const char* arg, uint64_t now_ms) {
  char logged[sizeof(notice_)];
  nbt::ui::textf(logged, sizeof(logged),
                 nbt::ui::text_in(nbt::ui::kit::kTexts, id, nbt::ui::kEnglish), arg);
  nbt::ui::textf(notice_, sizeof(notice_), nbt::ui::kit::word(id), arg);
  notice_until_ms_ = now_ms + 3000;
  nbt::app::log_info("%s", logged);
}

void DoomVideo::count_frame(uint64_t now) {
  ++frames_;
  if (now - fps_since_ms_ >= 1000) {
    fps_ = frames_;
    frames_ = 0;
    fps_since_ms_ = now;
  }
}

void DoomVideo::fill_page(uint64_t now) {
  count_frame(now);
  page_.toast = notice_[0] && now < notice_until_ms_ ? notice_ : NULL;
  page_.badge = NULL;
  if (show_fps_) {
    char fps[12];
    snprintf(fps, sizeof(fps), "%u", fps_);
    nbt::ui::textf(fps_text_, sizeof(fps_text_), nbt::ui::kit::word(nbt::ui::kit::K_FPS), fps);
    page_.badge = fps_text_;
  }
}

void DoomVideo::present(const void* pixels, int width, int height, size_t pitch) {
  const uint64_t now = nbt::app::monotonic_ms();
  fill_page(now);
  /* Nothing over the frame (the usual case): the frame alone, no copy. */
  window_.present_over(nbt::ui::picture(pixels, width, height, pitch), page_, now);
}

void DoomVideo::swap() {
  const uint64_t now = nbt::app::monotonic_ms();
  fill_page(now);
  /* Nothing over the frame (the usual case): no GL call at all. */
  window_.draw_over(page_, now);
  window_.video().swap();
}

DoomVideo::~DoomVideo() {
  shutdown();
}

void DoomVideo::update_viewport_mapping(const AppSettings& settings) {
  const int w = window_.video().window_width();
  const int h = window_.video().window_height();
  gles2_set_viewport_mapping(w, h, log_w_, log_h_, 0, 0, w, h);
  gles2_set_gamma(brightness_to_gamma(settings.brightness));
}

bool DoomVideo::init(nbt::app::Lifecycle& lifecycle, const AppSettings& settings) {
  shutdown();
  /* Doom draws through the GLES2 shim, which counts on its GL state staying
   * as it set it: the notice and the counter put it back. */
  const nbt::ui::WindowConfig config = {"NBT Doom", 1280, 480, true, NULL, 0};
  if (!window_.open(lifecycle, config) || !window_.has_window()) return false;
  show_fps_ = settings.show_fps;
  cpu_ = window_.video().cpu_only();
  if (cpu_) {
    compute_logical_resolution(window_.video().window_width() / 2, window_.video().window_height() / 2, &log_w_,
                               &log_h_);
    nbt::app::log_info("video: frames drawn by the CPU, %dx%d", log_w_, log_h_);
    return true;
  }
  window_.keep_gl_state(true);
  compute_logical_resolution(window_.video().window_width(), window_.video().window_height(), &log_w_,
                             &log_h_);
  update_viewport_mapping(settings);
  nbt::app::log_stage("video.shaders");
  if (!gles2_batch_init()) {
    nbt::app::log_info("gles2_batch_init failed");
    shutdown();
    return false;
  }
  batch_ready_ = true;
  return true;
}

void DoomVideo::apply_settings(const AppSettings& settings) {
  show_fps_ = settings.show_fps;
  if (!ready() || cpu_) return;
  update_viewport_mapping(settings);
}

void DoomVideo::shutdown() {
  if (batch_ready_) {
    gles2_batch_shutdown(); /* while the context is still current */
    batch_ready_ = false;
  }
  window_.close();
}

void DoomVideo::poll_host_events(HostInputState* out) {
  if (!out) return;
  out->turn_delta = 0;
  out->use_tap = false;
  out->escape_tap = false;
  out->weapon_next_tap = false;
  out->enter_tap = false;
  out->backspace_tap = false;
  out->menu_up_tap = false;
  out->menu_down_tap = false;
  out->menu_left_tap = false;
  out->menu_right_tap = false;
  out->closed = false;

  nbt::app::HostEvent ev;
  while (window_.video().poll_event(&ev)) {
    if (ev.type == nbt::app::HostEvent::kClose) {
      out->closed = true;
      continue;
    }
    if (ev.type == nbt::app::HostEvent::kResize) {
      if (!cpu_) gles2_set_viewport_mapping(ev.width, ev.height, log_w_, log_h_, 0, 0, ev.width, ev.height);
      continue;
    }
    const bool down = (ev.type == nbt::app::HostEvent::kKeyDown);
    const int k = ev.key;
    if (k == nbt::app::kHostKeyUp || k == 'w') {
      out->forward = down;
      if (down) out->menu_up_tap = true;
    } else if (k == nbt::app::kHostKeyDown || k == 's') {
      out->backward = down;
      if (down) out->menu_down_tap = true;
    } else if (k == 'a') {
      out->strafe_left = down;
      if (down) out->menu_left_tap = true;
    } else if (k == 'd') {
      out->strafe_right = down;
      if (down) out->menu_right_tap = true;
    } else if (k == nbt::app::kHostKeyLeft || k == 'q') {
      if (down) {
        out->turn_delta -= 64;
        out->menu_up_tap = true;
      }
    } else if (k == nbt::app::kHostKeyRight || k == 'e') {
      if (down) {
        out->turn_delta += 64;
        out->menu_down_tap = true;
      }
    } else if (k == nbt::app::kHostKeyLeftCtrl || k == nbt::app::kHostKeyRightCtrl || k == 'f') {
      out->fire = down;
    } else if (k == nbt::app::kHostKeyReturn) {
      out->fire = down;
      if (down) out->enter_tap = true;
    } else if (k == ' ') {
      if (down) out->use_tap = true;
    } else if (k == nbt::app::kHostKeyTab) {
      if (down) out->weapon_next_tap = true;
    } else if (k == nbt::app::kHostKeyEscape) {
      if (down) out->escape_tap = true;
    } else if (k == nbt::app::kHostKeyBackspace) {
      if (down) out->backspace_tap = true;
    }
  }
}

}  // namespace nbt_doom
