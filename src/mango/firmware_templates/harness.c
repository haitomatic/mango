/* Host replay of the generated controller. Reads a scenario on standard input and writes the
 * same CSV trace Mango's virtual controller writes, so the two can be compared byte for byte.
 *
 * Scenario lines, in any order:
 *   ticks N               Ticks to replay, from 0
 *   event T NAME          start, cancel, reset, fault, or fault:REASON at tick T
 *   silent I T            Actuator I stops reporting counts from tick T
 *   reversed I            Actuator I's encoder counts the wrong way
 *   missed I T N          Actuator I's encoder loses N counts at tick T
 *   move TICKS C... D...  Replaces the program: one count and one duty per actuator
 *   counts T C...         The reading each actuator delivers at tick T, or - for none
 *
 * Without counts lines the plant is ideal: a driven actuator reaches its setpoint by the next
 * tick. Counts lines replay readings recorded from Mango's motor model instead; they must cover
 * every tick in order and cannot be mixed with silent, reversed or missed.
 */
#include <ctype.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mango_config.h"
#include "mango_controller.h"

#define REASONS 16
#define REASON_SIZE 65
#define TEXT 512   /* One scenario line */
#define NAME 96    /* An event: "fault:" and a 64-character reason */
#define FAULT 96   /* A fault: "feedback_lost:" and a 64-character actuator ID */
#define ITEM 128   /* One note: "ignored:" and an event, or "fault:" and a fault */
#define NOTES 1536 /* A transition, up to MG_MAX_EVENTS ignored events and a progress note */

static const char *const MODES[] = {"idle", "running", "done", "cancelled", "fault"};
static const char *const EVENTS[] = {"fault", "cancel", "reset", "start"};
static const char *const FUNCTIONS[] = {"forward", "reverse", "brake", "coast"};
enum { FORWARD, REVERSE, BRAKE, COAST };

typedef struct {
    int32_t tick;
    mg_event event;
} timed_event;

typedef struct {
    int32_t actuator, tick, counts;
} lost_counts;

static char reasons[REASONS][REASON_SIZE]; /* Fault reason code k names reasons[k - 1] */
static int reason_count;

static int fail(int line, const char *message) {
    fprintf(stderr, "scenario line %d: %s\n", line, message);
    return 2;
}

static int number(const char *text, long low, long high, int32_t *value) {
    char *end;
    long parsed = strtol(text, &end, 10);
    if (end == text || *end || parsed < low || parsed > high) {
        return -1;
    }
    *value = (int32_t)parsed;
    return 0;
}

static int event_of(const char *text, mg_event *event) {
    const char *colon = strchr(text, ':');
    size_t length = colon ? (size_t)(colon - text) : strlen(text);
    for (int k = 0; k < 4; k++) {
        if (strlen(EVENTS[k]) == length && !strncmp(text, EVENTS[k], length)) {
            event->kind = (mg_event_kind)k;
            event->reason = 0;
            if (!colon) {
                return 0;
            }
            const char *reason = colon + 1;
            size_t size = strlen(reason);
            if (event->kind != MG_EVENT_FAULT || size == 0 || size >= REASON_SIZE) {
                return -1;
            }
            for (size_t c = 0; c < size; c++) {
                if (!isalnum((unsigned char)reason[c]) && reason[c] != '_' && reason[c] != '-') {
                    return -1;
                }
            }
            for (int r = 0; r < reason_count; r++) {
                if (!strcmp(reasons[r], reason)) {
                    event->reason = r + 1;
                    return 0;
                }
            }
            if (reason_count == REASONS) {
                return -1;
            }
            memcpy(reasons[reason_count], reason, size + 1);
            event->reason = ++reason_count;
            return 0;
        }
    }
    return -1;
}

static void event_text(const mg_event *event, char *out, size_t size) {
    if (event->reason) {
        snprintf(out, size, "%s:%s", EVENTS[event->kind], reasons[event->reason - 1]);
    } else {
        snprintf(out, size, "%s", EVENTS[event->kind]);
    }
}

static void fault_text(const mg_state *state, char *out, size_t size) {
    switch (state->fault) {
    case MG_FAULT_REQUESTED:
        snprintf(out, size, "%s", state->fault_arg ? reasons[state->fault_arg - 1] : "requested");
        break;
    case MG_FAULT_FEEDBACK_LOST:
        snprintf(out, size, "feedback_lost:%s", mg_actuator_ids[state->fault_arg]);
        break;
    case MG_FAULT_TIMEOUT:
        snprintf(out, size, "timeout:move_%d", (int)state->fault_arg + 1);
        break;
    case MG_FAULT_TRACKING:
        snprintf(out, size, "tracking:%s", mg_actuator_ids[state->fault_arg]);
        break;
    default:
        out[0] = '\0';
    }
}

/* Bridge function of static input levels. IN/IN: TI DRV8833 SLVSAR1E Table 1.
 * PHASE/ENABLE, keyed (PHASE, ENABLE): TI DRV8835 SLVSB18H Table 4. */
static int truth(mg_control control, int in1, int in2) {
    if (control == MG_IN_IN) {
        return in1 ? (in2 ? BRAKE : FORWARD) : (in2 ? REVERSE : COAST);
    }
    return in2 ? (in1 ? REVERSE : FORWARD) : BRAKE;
}

/* Share of an edge-aligned PWM period in each bridge function, as "name:permille" pairs. */
static void shares(mg_control control, const int32_t high[2], char *out, size_t size) {
    int32_t edges[4] = {0, high[0], high[1], 1000}, share[4] = {0};
    for (int i = 1; i < 4; i++) {
        for (int j = i; j > 0 && edges[j - 1] > edges[j]; j--) {
            int32_t swap = edges[j];
            edges[j] = edges[j - 1];
            edges[j - 1] = swap;
        }
    }
    for (int i = 0; i < 3; i++) {
        if (edges[i] < edges[i + 1]) {
            share[truth(control, edges[i] < high[0], edges[i] < high[1])] += edges[i + 1] - edges[i];
        }
    }
    size_t used = 0;
    out[0] = '\0';
    for (int f = 0; f < 4; f++) {
        if (share[f]) {
            used += (size_t)snprintf(out + used, size - used, "%s%s:%d", used ? " " : "", FUNCTIONS[f], (int)share[f]);
        }
    }
}

static void append(char *out, size_t size, const char *text) {
    size_t used = strlen(out);
    snprintf(out + used, size - used, "%s%s", used ? " " : "", text);
}

int main(void) {
    const int32_t n = MG_ACTUATORS;
    int32_t ticks = -1, silent[MG_ACTUATORS];
    bool reversed[MG_ACTUATORS] = {false};
    for (int32_t i = 0; i < n; i++) {
        silent[i] = INT32_MAX;
    }
    timed_event *events = NULL;
    lost_counts *missed = NULL;
    mg_move *moves = NULL;
    int32_t *recorded = NULL; /* MG_ACTUATORS readings per tick; INT32_MIN where none arrived */
    size_t event_count = 0, missed_count = 0, move_count = 0, recorded_ticks = 0;
    bool changed = false; /* A silent, reversed or missed line */
    char line[TEXT];
    int at = 0;

    while (fgets(line, sizeof line, stdin)) {
        at++;
        if (!strchr(line, '\n') && !feof(stdin)) {
            return fail(at, "line too long");
        }
        char *words[2 + 2 * MG_ACTUATORS + 1];
        int count = 0;
        for (char *word = strtok(line, " \t\r\n"); word; word = strtok(NULL, " \t\r\n")) {
            if (count == (int)(sizeof words / sizeof words[0])) {
                return fail(at, "too many values");
            }
            words[count++] = word;
        }
        if (!count) {
            continue;
        }
        if (!strcmp(words[0], "ticks") && count == 2) {
            if (number(words[1], 0, 10000000, &ticks)) {
                return fail(at, "ticks must be 0 to 10000000");
            }
        } else if (!strcmp(words[0], "event") && count == 3) {
            timed_event item;
            if (number(words[1], 0, INT32_MAX, &item.tick) || event_of(words[2], &item.event)) {
                return fail(at, "expected event TICK start|cancel|reset|fault[:REASON]");
            }
            timed_event *grown = realloc(events, (event_count + 1) * sizeof *events);
            if (!grown) {
                return fail(at, "out of memory");
            }
            events = grown;
            events[event_count++] = item;
        } else if (!strcmp(words[0], "silent") && count == 3) {
            int32_t index, from;
            if (number(words[1], 0, n - 1, &index) || number(words[2], 0, INT32_MAX, &from)) {
                return fail(at, "expected silent ACTUATOR TICK");
            }
            silent[index] = from;
            changed = true;
        } else if (!strcmp(words[0], "counts") && count == 2 + n) {
            int32_t at_tick;
            if (number(words[1], 0, INT32_MAX, &at_tick) || (size_t)at_tick != recorded_ticks) {
                return fail(at, "counts lines must cover ticks 0, 1, 2 and on, in order");
            }
            int32_t *grown = realloc(recorded, (recorded_ticks + 1) * MG_ACTUATORS * sizeof *recorded);
            if (!grown) {
                return fail(at, "out of memory");
            }
            recorded = grown;
            for (int32_t i = 0; i < n; i++) {
                int32_t *slot = &recorded[recorded_ticks * MG_ACTUATORS + (size_t)i];
                if (!strcmp(words[2 + i], "-")) {
                    *slot = INT32_MIN;
                } else if (number(words[2 + i], INT32_MIN / 2, INT32_MAX / 2, slot)) {
                    return fail(at, "expected counts TICK and a whole count or - per actuator");
                }
            }
            recorded_ticks++;
        } else if (!strcmp(words[0], "reversed") && count == 2) {
            int32_t index;
            if (number(words[1], 0, n - 1, &index)) {
                return fail(at, "expected reversed ACTUATOR");
            }
            reversed[index] = true;
            changed = true;
        } else if (!strcmp(words[0], "missed") && count == 4) {
            lost_counts item;
            if (number(words[1], 0, n - 1, &item.actuator) || number(words[2], 0, INT32_MAX, &item.tick) ||
                number(words[3], -1000000, 1000000, &item.counts)) {
                return fail(at, "expected missed ACTUATOR TICK COUNTS");
            }
            lost_counts *grown = realloc(missed, (missed_count + 1) * sizeof *missed);
            if (!grown) {
                return fail(at, "out of memory");
            }
            missed = grown;
            missed[missed_count++] = item;
            changed = true;
        } else if (!strcmp(words[0], "move") && count == 2 + 2 * n) {
            mg_move move = {0};
            if (number(words[1], 1, INT32_MAX, &move.ticks)) {
                return fail(at, "move ticks must be positive");
            }
            for (int32_t i = 0; i < n; i++) {
                if (number(words[2 + i], INT32_MIN / 4, INT32_MAX / 4, &move.counts[i]) ||
                    number(words[2 + n + i], 0, 1000, &move.duty[i])) {
                    return fail(at, "move needs whole counts and duty 0 to 1000 per actuator");
                }
            }
            mg_move *grown = realloc(moves, (move_count + 1) * sizeof *moves);
            if (!grown) {
                return fail(at, "out of memory");
            }
            moves = grown;
            moves[move_count++] = move;
        } else {
            return fail(at, "unknown line");
        }
    }
    if (ticks < 0) {
        return fail(at, "missing ticks");
    }
    if (recorded_ticks && ((size_t)ticks != recorded_ticks || changed)) {
        return fail(at, "counts lines need one per tick and no silent, reversed or missed lines");
    }

    mg_config config = mg_config_data;
    if (move_count) {
        config.program = moves;
        config.moves = (int32_t)move_count;
    }

    printf("tick,state,move,events,fault");
    for (int32_t i = 0; i < n; i++) {
        const char *id = mg_actuator_ids[i];
        printf(",%s.target,%s.setpoint,%s.observed,%s.drive,%s.output", id, id, id, id, id);
    }
    for (int32_t i = 0; i < n; i++) {
        printf(",%s,%s", mg_control_pins[i][0], mg_control_pins[i][1]);
    }
    printf("\n");

    mg_state state;
    mg_initial(&config, &state);
    int32_t position[MG_ACTUATORS] = {0};
    for (int32_t tick = 0; tick < ticks; tick++) {
        mg_sample sample = {0};
        for (int32_t i = 0; i < n; i++) {
            if (recorded_ticks) {
                int32_t value = recorded[(size_t)tick * MG_ACTUATORS + (size_t)i];
                sample.present[i] = value != INT32_MIN;
                sample.count[i] = sample.present[i] ? value : 0;
                continue;
            }
            sample.present[i] = tick < silent[i];
            sample.count[i] = reversed[i] ? -position[i] : position[i];
            for (size_t k = 0; k < missed_count; k++) {
                if (missed[k].actuator == i && tick >= missed[k].tick) {
                    sample.count[i] -= missed[k].counts;
                }
            }
        }
        for (size_t k = 0; k < event_count; k++) {
            if (events[k].tick == tick) {
                if (sample.event_count == MG_MAX_EVENTS) {
                    fprintf(stderr, "tick %d has more than %d events\n", (int)tick, MG_MAX_EVENTS);
                    return 2;
                }
                sample.events[sample.event_count++] = events[k].event;
            }
        }
        mg_outputs out;
        if (mg_step(&config, &state, tick, &sample, &state, &out)) {
            fprintf(stderr, "tick %d: the controller rejected its input\n", (int)tick);
            return 3;
        }

        char notes[NOTES] = "", text[ITEM], fault[FAULT];
        fault_text(&state, fault, sizeof fault);
        static const char *const TRANSITIONS[] = {"", "fault", "cancel", "reset", "start"};
        if (out.note == MG_NOTE_FAULT) {
            snprintf(text, sizeof text, "fault:%s", fault);
            append(notes, sizeof notes, text);
        } else if (out.note != MG_NOTE_NONE) {
            append(notes, sizeof notes, TRANSITIONS[out.note]);
        }
        for (int32_t k = 0; k < sample.event_count; k++) {
            if (k != out.accepted) {
                char name[NAME];
                event_text(&sample.events[k], name, sizeof name);
                snprintf(text, sizeof text, "ignored:%s", name);
                append(notes, sizeof notes, text);
            }
        }
        if (out.progress > 0) {
            snprintf(text, sizeof text, "move:%d", (int)out.progress);
            append(notes, sizeof notes, text);
        } else if (out.progress < 0) {
            append(notes, sizeof notes, "done");
        }

        printf("%d,%s,", (int)tick, MODES[state.mode]);
        if (state.mode == MG_RUNNING) {
            printf("%d", (int)state.move + 1);
        }
        printf(",%s,%s", notes, fault);
        int32_t pins[MG_ACTUATORS][2];
        for (int32_t i = 0; i < n; i++) {
            if (mg_levels(config.control, config.polarity[i] * out.drive[i], out.stop, pins[i])) {
                fprintf(stderr, "tick %d: the driver cannot produce the requested stop\n", (int)tick);
                return 3;
            }
            shares(config.control, pins[i], text, sizeof text);
            if (out.running) {
                printf(",%d,%d", (int)out.target[i], (int)out.setpoint[i]);
            } else {
                printf(",,");
            }
            if (sample.present[i]) {
                printf(",%d", (int)sample.count[i]);
            } else {
                printf(",");
            }
            printf(",%d,%s", (int)out.drive[i], text);
        }
        for (int32_t i = 0; i < n; i++) {
            printf(",%d,%d", (int)pins[i][0], (int)pins[i][1]);
        }
        printf("\n");
        for (int32_t i = 0; i < n; i++) {
            if (out.drive[i]) {
                position[i] = out.setpoint[i];
            }
        }
    }
    free(events);
    free(missed);
    free(moves);
    free(recorded);
    return ferror(stdout) ? 4 : 0;
}
