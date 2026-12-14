/* Raspberry Pi Pico board support for the Mango controller.
 *
 * Every tick: read the encoder counts, step the controller, set the PWM levels. The controller
 * core is the same file the host build replays, so the decisions match the virtual controller.
 * What this file adds is untested on hardware: PWM timing, encoder decoding and serial input.
 *
 * Serial over USB: s start, c cancel, r reset, f fault. The controller reports each transition.
 * A tick that starts late raises an overrun fault, which stops every motor.
 */
#include <stdio.h>

#include "hardware/clocks.h"
#include "hardware/gpio.h"
#include "hardware/pwm.h"
#include "hardware/sync.h"
#include "pico/stdlib.h"

#include "mango_board.h"
#include "mango_config.h"
#include "mango_controller.h"

enum { REASON_COMMAND = 1, REASON_OVERRUN = 2 };
static const char *const REASONS[] = {"requested", "command", "overrun"};
static const char *const MODES[] = {"idle", "running", "done", "cancelled", "fault"};

static volatile int32_t counts[MG_ACTUATORS];
static volatile uint8_t phases[MG_ACTUATORS];
static volatile uint32_t ticks_due;

/* x4 quadrature decoding, indexed (previous AB << 2) | current AB. A leading B counts up.
 * A skipped state (both phases changed at once) counts nothing. */
static const int8_t STEP[16] = {0, -1, 1, 0, 1, 0, 0, -1, -1, 0, 0, 1, 0, 1, -1, 0};

static uint8_t phase_of(int i) {
    return (uint8_t)((gpio_get(mg_feedback_gpio[i][0]) << 1) | gpio_get(mg_feedback_gpio[i][1]));
}

static void on_edge(uint gpio, uint32_t events) {
    (void)events;
    for (int i = 0; i < MG_ACTUATORS; i++) {
        if (gpio == mg_feedback_gpio[i][0] || gpio == mg_feedback_gpio[i][1]) {
            uint8_t now = phase_of(i);
            counts[i] += STEP[(phases[i] << 2) | now];
            phases[i] = now;
        }
    }
}

static bool on_tick(repeating_timer_t *timer) {
    (void)timer;
    ticks_due++;
    return true;
}

static void apply(const mg_outputs *out) {
    for (int i = 0; i < MG_ACTUATORS; i++) {
        int32_t high[2];
        if (mg_levels(mg_config_data.control, mg_config_data.polarity[i] * out->drive[i], out->stop, high)) {
            mg_levels(mg_config_data.control, 0, MG_STOP_BRAKE, high);
        }
        for (int k = 0; k < 2; k++) {
            uint gpio = mg_control_gpio[i][k];
            /* Level 1000 exceeds the wrap of 999, so the output stays high for the whole period. */
            pwm_set_chan_level(pwm_gpio_to_slice_num(gpio), pwm_gpio_to_channel(gpio), (uint16_t)high[k]);
        }
    }
}

static void setup(void) {
    /* f_PWM = f_sys / ((wrap + 1) x divider): RP2040 datasheet 4.5.2.6. The divider has 4 fraction bits. */
    uint32_t period = (MG_PWM_WRAP + 1u) * MG_PWM_HZ;
    uint32_t sixteenths = (uint32_t)(((uint64_t)clock_get_hz(clk_sys) * 16u + period / 2u) / period);
    uint32_t slices = 0;
    mg_outputs stopped = {0};
    stopped.stop = MG_STOP_BRAKE;
    for (int i = 0; i < MG_ACTUATORS; i++) {
        for (int k = 0; k < 2; k++) {
            uint slice = pwm_gpio_to_slice_num(mg_control_gpio[i][k]);
            pwm_set_wrap(slice, MG_PWM_WRAP);
            pwm_set_clkdiv_int_frac4(slice, (uint8_t)(sixteenths / 16u), (uint8_t)(sixteenths % 16u));
            slices |= 1u << slice;
        }
    }
    apply(&stopped);
    for (int i = 0; i < MG_ACTUATORS; i++) {
        for (int k = 0; k < 2; k++) {
            gpio_set_function(mg_control_gpio[i][k], GPIO_FUNC_PWM);
        }
    }
    pwm_set_mask_enabled(slices); /* Start every slice together so the inputs of one channel stay aligned */

    for (int i = 0; i < MG_ACTUATORS; i++) {
        for (int k = 0; k < 2; k++) {
            uint gpio = mg_feedback_gpio[i][k];
            gpio_init(gpio);
            gpio_set_dir(gpio, GPIO_IN);
            gpio_pull_up(gpio);
        }
        phases[i] = phase_of(i);
    }
    for (int i = 0; i < MG_ACTUATORS; i++) {
        for (int k = 0; k < 2; k++) {
            gpio_set_irq_enabled_with_callback(mg_feedback_gpio[i][k], GPIO_IRQ_EDGE_RISE | GPIO_IRQ_EDGE_FALL,
                                               true, &on_edge);
        }
    }
}

static void report(int32_t tick, const mg_state *state, const mg_outputs *out) {
    if (out->note == MG_NOTE_NONE && out->progress == 0) {
        return;
    }
    printf("%ld %s", (long)tick, MODES[state->mode]);
    if (state->mode == MG_RUNNING) {
        printf(" move %ld", (long)state->move + 1);
    }
    if (state->fault == MG_FAULT_REQUESTED) {
        printf(" fault %s", REASONS[state->fault_arg]);
    } else if (state->fault == MG_FAULT_FEEDBACK_LOST) {
        printf(" fault feedback_lost:%s", mg_actuator_ids[state->fault_arg]);
    } else if (state->fault == MG_FAULT_TIMEOUT) {
        printf(" fault timeout:move_%ld", (long)state->fault_arg + 1);
    } else if (state->fault == MG_FAULT_TRACKING) {
        printf(" fault tracking:%s", mg_actuator_ids[state->fault_arg]);
    }
    printf("\n");
}

static void queue(mg_sample *sample, mg_event_kind kind, int32_t reason) {
    if (sample->event_count < MG_MAX_EVENTS) {
        sample->events[sample->event_count].kind = kind;
        sample->events[sample->event_count].reason = reason;
        sample->event_count++;
    }
}

int main(void) {
    stdio_init_all();
    setup();
    mg_state state;
    mg_initial(&mg_config_data, &state);
    printf("Mango firmware for %s. Send s to start, c to cancel, r to reset, f to stop with a fault.\n",
           MG_CANDIDATE);

    repeating_timer_t timer;
    add_repeating_timer_us(-(int64_t)MG_TICK_US, on_tick, NULL, &timer);
    mg_sample sample = {0};
    uint32_t handled = 0;
    int32_t tick = 0;
    for (;;) {
        int c = getchar_timeout_us(0);
        if (c == 's') {
            queue(&sample, MG_EVENT_START, 0);
        } else if (c == 'c') {
            queue(&sample, MG_EVENT_CANCEL, 0);
        } else if (c == 'r') {
            queue(&sample, MG_EVENT_RESET, 0);
        } else if (c == 'f') {
            queue(&sample, MG_EVENT_FAULT, REASON_COMMAND);
        }
        uint32_t due = ticks_due;
        if (due == handled) {
            continue;
        }
        if (due - handled > 1u) {
            queue(&sample, MG_EVENT_FAULT, REASON_OVERRUN);
        }
        tick += (int32_t)(due - handled - 1u);
        handled = due;

        uint32_t saved = save_and_disable_interrupts();
        for (int i = 0; i < MG_ACTUATORS; i++) {
            sample.count[i] = counts[i];
            sample.present[i] = true;
        }
        restore_interrupts(saved);
        mg_outputs out;
        if (mg_step(&mg_config_data, &state, tick, &sample, &state, &out)) {
            out = (mg_outputs){0};
            out.stop = MG_STOP_BRAKE;
            state.mode = MG_FAULT;
        }
        apply(&out);
        report(tick, &state, &out);
        sample.event_count = 0;
        tick++;
    }
}
