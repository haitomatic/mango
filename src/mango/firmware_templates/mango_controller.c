/* Mango controller core. See mango_controller.h for the rules this file implements. */
#include "mango_controller.h"

#include <stddef.h>

static int32_t clamp(int64_t value, int32_t low, int32_t high) {
    return value < low ? low : value > high ? high : (int32_t)value;
}

int32_t mg_ramp(int32_t counts, int32_t elapsed, int32_t ticks) {
    int64_t size = counts < 0 ? -(int64_t)counts : counts;
    int64_t travel = (2 * size * elapsed + ticks) / (2 * (int64_t)ticks);
    return (int32_t)(counts < 0 ? -travel : travel);
}

static bool arrived(const mg_config *config, const mg_move *move, const int32_t *origin, const int32_t *base,
                    const int32_t *last) {
    for (int32_t i = 0; i < config->actuators; i++) {
        int64_t miss = (int64_t)origin[i] + base[i] + move->counts[i] - last[i];
        if ((miss < 0 ? -miss : miss) > config->tolerance) {
            return false;
        }
    }
    return true;
}

static int64_t magnitude(int64_t value) {
    return value < 0 ? -value : value;
}

/* Rule 5: lift a nonzero command above the duty at which friction holds the motor. */
static int32_t compensate(int32_t command, int32_t forward, int64_t error, int32_t start, int32_t tolerance) {
    if (!start) {
        return command;
    }
    if ((!forward && magnitude(error) <= tolerance) || !command) {
        return 0;
    }
    int64_t size = start + (magnitude(command) * (1000 - start) + 500) / 1000;
    return (int32_t)(command > 0 ? size : -size);
}

static int first_event(const mg_sample *sample, const bool *used, mg_event_kind kind) {
    for (int32_t k = 0; k < sample->event_count; k++) {
        if (!used[k] && sample->events[k].kind == kind) {
            return (int)k;
        }
    }
    return -1;
}

void mg_initial(const mg_config *config, mg_state *state) {
    (void)config;
    *state = (mg_state){0};
    state->mode = MG_IDLE;
    state->move = -1;
    state->fault = MG_FAULT_NONE;
}

int mg_step(const mg_config *config, const mg_state *state, int32_t tick, const mg_sample *sample,
            mg_state *next, mg_outputs *out) {
    int32_t n = config->actuators;
    if (n < 1 || n > MG_MAX_ACTUATORS || config->moves < 1 || sample->event_count < 0 ||
        sample->event_count > MG_MAX_EVENTS) {
        return -1;
    }
    for (int32_t k = 0; k < sample->event_count; k++) {
        const mg_event *event = &sample->events[k];
        /* Unsigned, so a negative value is out of range too. GCC treats this enum as unsigned. */
        if ((unsigned)event->kind > (unsigned)MG_EVENT_START || (event->reason && event->kind != MG_EVENT_FAULT)) {
            return -1;
        }
    }

    mg_state s = *state;
    bool moved = false; /* Any count changed this tick */
    for (int32_t i = 0; i < n; i++) {
        bool same = !sample->present[i] || sample->count[i] == state->last[i];
        moved = moved || !same;
        s.quiet[i] = state->driving[i] && same ? state->quiet[i] + 1 : 0;
        s.last[i] = sample->present[i] ? sample->count[i] : state->last[i];
    }
    *out = (mg_outputs){0};
    out->accepted = -1;

    /* Detect a fault while running: lost feedback, then tracking, then a move that missed its time. */
    mg_fault_kind detected = MG_FAULT_NONE;
    int32_t detected_arg = 0;
    if (s.mode == MG_RUNNING) {
        const mg_move *current = &config->program[s.move];
        int32_t now = tick - s.begun < current->ticks ? tick - s.begun : current->ticks;
        for (int32_t i = 0; i < n && detected == MG_FAULT_NONE; i++) {
            if (s.quiet[i] >= config->timeout) {
                detected = MG_FAULT_FEEDBACK_LOST;
                detected_arg = i;
            }
        }
        for (int32_t i = 0; i < n && detected == MG_FAULT_NONE && config->tracking; i++) {
            int64_t error = (int64_t)s.origin[i] + s.base[i] + mg_ramp(current->counts[i], now, current->ticks) - s.last[i];
            if (magnitude(error) > config->tracking) {
                detected = MG_FAULT_TRACKING;
                detected_arg = i;
            }
        }
        if (detected == MG_FAULT_NONE && tick - s.begun - current->ticks >= config->settle &&
            !arrived(config, current, s.origin, s.base, s.last)) {
            detected = MG_FAULT_TIMEOUT;
            detected_arg = s.move;
        }
    }

    /* At most one transition: fault > cancel > reset > start. */
    bool used[MG_MAX_EVENTS] = {false};
    int requested = first_event(sample, used, MG_EVENT_FAULT);
    if ((requested >= 0 || detected != MG_FAULT_NONE) && s.mode != MG_FAULT) {
        out->accepted = requested;
        if (requested >= 0) {
            s.fault = MG_FAULT_REQUESTED;
            s.fault_arg = sample->events[requested].reason;
        } else {
            s.fault = detected;
            s.fault_arg = detected_arg;
        }
        s.mode = MG_FAULT;
        out->note = MG_NOTE_FAULT;
    } else if (s.mode != MG_FAULT || requested < 0) {
        static const struct {
            mg_event_kind kind;
            unsigned from; /* Bit mask of the modes it leaves */
            mg_mode after;
            mg_note note;
        } rules[] = {
            {MG_EVENT_CANCEL, 1u << MG_RUNNING, MG_CANCELLED, MG_NOTE_CANCEL},
            {MG_EVENT_RESET, (1u << MG_FAULT) | (1u << MG_CANCELLED) | (1u << MG_DONE), MG_IDLE, MG_NOTE_RESET},
            {MG_EVENT_START, 1u << MG_IDLE, MG_RUNNING, MG_NOTE_START},
        };
        for (size_t r = 0; r < sizeof rules / sizeof rules[0]; r++) {
            int index = first_event(sample, used, rules[r].kind);
            if (index >= 0 && (rules[r].from & (1u << s.mode))) {
                out->accepted = index;
                out->note = rules[r].note;
                s.mode = rules[r].after;
                break;
            }
        }
        if (out->note == MG_NOTE_RESET) {
            s.fault = MG_FAULT_NONE;
            s.fault_arg = 0;
        } else if (out->note == MG_NOTE_START) {
            s.move = 0;
            s.begun = tick;
            for (int32_t i = 0; i < n; i++) {
                s.base[i] = 0;
                s.origin[i] = s.last[i];
            }
        }
    }

    /* Advance through completed moves. A new move has at least one tick, so at most one ends. */
    if (s.mode == MG_RUNNING) {
        const mg_move *current = &config->program[s.move];
        if (tick - s.begun >= current->ticks && arrived(config, current, s.origin, s.base, s.last) &&
            !(config->rest && moved)) {
            for (int32_t i = 0; i < n; i++) {
                s.base[i] += current->counts[i];
            }
            s.move += 1;
            s.begun = tick;
            if (s.move == config->moves) {
                s.mode = MG_DONE;
                out->progress = -1;
            } else {
                out->progress = s.move + 1;
            }
        }
    }

    if (s.mode != MG_RUNNING) {
        if (s.mode == MG_IDLE) {
            s.move = -1;
        }
        for (int32_t i = 0; i < n; i++) {
            s.quiet[i] = 0;
            s.driving[i] = false;
            s.boost[i] = 0;
        }
        out->stop = s.mode == MG_FAULT ? config->fault_stop : MG_STOP_BRAKE;
        *next = s;
        return 0;
    }

    const mg_move *current = &config->program[s.move];
    int32_t elapsed = tick - s.begun;
    int32_t now = elapsed < current->ticks ? elapsed : current->ticks;
    int32_t ahead = elapsed + 1 < current->ticks ? elapsed + 1 : current->ticks;
    out->running = true;
    out->stop = MG_STOP_BRAKE;
    for (int32_t i = 0; i < n; i++) {
        int32_t travel = current->counts[i];
        int64_t start = (int64_t)s.origin[i] + s.base[i];
        int64_t error = start + mg_ramp(travel, now, current->ticks) - s.last[i];
        int32_t forward = 0;
        if (elapsed < current->ticks && travel) {
            forward = travel > 0 ? current->duty[i] : -current->duty[i];
        }
        int32_t boost = elapsed ? s.boost[i] : 0; /* Each move starts without boost */
        if (magnitude(error) <= config->tolerance || (boost && (boost > 0) != (error > 0))) {
            boost = 0;
        } else if (config->boost && s.quiet[i] && !forward) {
            boost = clamp((int64_t)boost + (error > 0 ? config->boost : -config->boost), -1000, 1000);
        }
        s.boost[i] = boost;
        int32_t command = clamp(forward + (int64_t)config->gain * error + boost, -1000, 1000);
        out->drive[i] = compensate(command, forward, error, config->start[i], config->tolerance);
        out->setpoint[i] = (int32_t)(start + mg_ramp(travel, ahead, current->ticks));
        out->target[i] = (int32_t)(start + travel);
        s.driving[i] = out->drive[i] != 0;
    }
    *next = s;
    return 0;
}

int mg_levels(mg_control control, int32_t drive, mg_stop stop, int32_t high[2]) {
    if (control == MG_IN_IN) {
        if (drive) {
            high[0] = drive > 0 ? 1000 : 1000 + drive;
            high[1] = drive > 0 ? 1000 - drive : 1000;
        } else {
            high[0] = high[1] = stop == MG_STOP_BRAKE ? 1000 : 0;
        }
        return 0;
    }
    if (control == MG_PHASE_ENABLE) {
        if (drive) {
            high[0] = drive > 0 ? 0 : 1000;
            high[1] = drive > 0 ? drive : -drive;
            return 0;
        }
        if (stop != MG_STOP_BRAKE) {
            return -1;
        }
        high[0] = high[1] = 0;
        return 0;
    }
    return -1;
}
