// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef NBT_DOOM_VIDEO_HPP
#define NBT_DOOM_VIDEO_HPP

#include <stdint.h>

#include "doom_settings.hpp"
#include "nbt/app/lifecycle.hpp"
#include "nbt/app/video.hpp"
#include "nbt/ui/kit_text.hpp"
#include "nbt/ui/page.hpp"
#include "nbt/ui/window.hpp"

namespace nbt_doom {

/* The host keyboard as Doom controls (desktop runs only). */
struct HostInputState {
  int turn_delta;
  bool forward;
  bool backward;
  bool strafe_left;
  bool strafe_right;
  bool fire;
  bool use_tap;
  bool escape_tap;
  bool weapon_next_tap;
  bool enter_tap;
  bool backspace_tap;
  bool menu_up_tap;
  bool menu_down_tap;
  bool menu_left_tap;
  bool menu_right_tap;
  bool closed;
};

/* PrBoom+'s render size for a window: the window itself, at least 320x200. */
void compute_logical_resolution(int win_w, int win_h, int* out_w, int* out_h);

/* The SDK's window (its UI kit's, in NBT Manager's theme and language) with
 * Doom's rendering set-up: the GLES2 shim's batch, viewport mapping and
 * gamma from the brightness setting; over Doom's frame, only when there is
 * one, a notice and the Show FPS counter. Where the display takes frames
 * drawn by the CPU only (the original NBT: cpu_only()), PrBoom+'s software
 * renderer draws at half the window's size and present() shows its frames,
 * the notice and the counter over them (Window::present_over). */
class DoomVideo {
 public:
  DoomVideo();
  ~DoomVideo();

  bool init(nbt::app::Lifecycle& lifecycle, const AppSettings& settings);
  void apply_settings(const AppSettings& settings);
  void begin_frame() {}
  /* The notice and the counter over Doom's frame, then the swap. */
  void swap();
  /* cpu_only(): a frame of the software renderer, XRGB8888, `pitch` bytes a
   * row, with the notice and the counter over it, shown. */
  void present(const void* pixels, int width, int height, size_t pitch);
  bool cpu_only() const { return cpu_; }
  void shutdown();
  /* One of the kit's texts at the bottom of the screen for 3 seconds (a pad
   * plugged in), in the language shown; logged in English. */
  void notice(nbt::ui::kit::TextId id, const char* arg, uint64_t now_ms);

  void poll_host_events(HostInputState* out);

  bool ready() const { return window_.has_window() && (batch_ready_ || cpu_); }
  int window_width() { return window_.video().window_width(); }
  int window_height() { return window_.video().window_height(); }
  int logical_width() const { return log_w_; }
  int logical_height() const { return log_h_; }

 private:
  DoomVideo(const DoomVideo&);
  DoomVideo& operator=(const DoomVideo&);

  void update_viewport_mapping(const AppSettings& settings);
  void count_frame(uint64_t now);
  /* The frame counted; the notice and the counter set in page_. */
  void fill_page(uint64_t now);

  nbt::ui::Window window_;
  nbt::ui::Page page_;
  bool batch_ready_;
  bool cpu_;
  bool show_fps_;
  int log_w_;
  int log_h_;
  unsigned frames_, fps_;
  uint64_t fps_since_ms_;
  char notice_[160];
  char fps_text_[32];
  uint64_t notice_until_ms_;
};

}  // namespace nbt_doom

#endif /* NBT_DOOM_VIDEO_HPP */
