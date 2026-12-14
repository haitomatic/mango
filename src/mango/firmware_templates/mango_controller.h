/* Mango controller core. Portable C11 with no board or library dependencies.
 *
 * This is the same controller as Mango's virtual controller (virtual_controller.py), rule for
 * rule, so a host build reproduces its traces byte for byte. Time is an integer tick count.
 * Travel is in encoder counts. A drive command is signed permille of full PWM.
 *
 * Order within one tick
 * 1. A missing reading keeps the last count. A driven actuator whose count did not change
 *    counts one quiet tick.
 * 2. At most one transition, highest first: fault > cancel > reset > start. A fault is
 *    requested by an event, or detected while running when an actuator stays quiet for
 *    `timeout` ticks or a move is still off target `settle` ticks after its time. Every other
 *    event that tick is ignored.
 * 3. While running, a move ends once its ticks elapse and every actuator is within
 *    `tolerance`. The next move begins at the same tick.
 * 4. Running: drive = feed-forward duty + gain x tracking error, clamped to +/-1000.
 *    Any other state commands zero on every channel.
 */
#ifndef MANGO_CONTROLLER_H
#define MANGO_CONTROLLER_H

#include <stdbool.h>
#include <stdint.h>

#define MG_MAX_ACTUATORS 4
#define MG_MAX_EVENTS 8

typedef enum { MG_IDLE, MG_RUNNING, MG_DONE, MG_CANCELLED, MG_FAULT } mg_mode;
typedef enum { MG_EVENT_FAULT, MG_EVENT_CANCEL, MG_EVENT_RESET, MG_EVENT_START } mg_event_kind;
typedef enum { MG_FAULT_NONE, MG_FAULT_REQUESTED, MG_FAULT_FEEDBACK_LOST, MG_FAULT_TIMEOUT } mg_fault_kind;
typedef enum { MG_NOTE_NONE, MG_NOTE_FAULT, MG_NOTE_CANCEL, MG_NOTE_RESET, MG_NOTE_START } mg_note;
typedef enum { MG_IN_IN, MG_PHASE_ENABLE } mg_control;
typedef enum { MG_STOP_BRAKE, MG_STOP_COAST } mg_stop;

typedef struct {
    mg_event_kind kind;
    int32_t reason; /* Fault reason code chosen by the caller. 0 means none. */
} mg_event;

typedef struct {
    int32_t ticks;
    int32_t counts[MG_MAX_ACTUATORS]; /* Signed travel per actuator */
    int32_t duty[MG_MAX_ACTUATORS];   /* Unsigned feed-forward permille */
} mg_move;

typedef struct {
    int32_t actuators;
    int32_t timeout;   /* Quiet ticks before feedback counts as lost */
    int32_t settle;    /* Ticks a move may run late before it times out */
    int32_t tolerance; /* Counts */
    int32_t gain;      /* Permille per count of tracking error */
    mg_control control;
    mg_stop fault_stop;
    int32_t polarity[MG_MAX_ACTUATORS]; /* -1 when the channel's outputs feed crossed windings */
    const mg_move *program;
    int32_t moves;
} mg_config;

typedef struct {
    mg_mode mode;
    int32_t move;  /* Program index while running */
    int32_t begun; /* Tick the current move began */
    int32_t base[MG_MAX_ACTUATORS];   /* Travel of completed moves, relative to origin */
    int32_t origin[MG_MAX_ACTUATORS]; /* Counts when the program started */
    int32_t last[MG_MAX_ACTUATORS];   /* Last reading */
    int32_t quiet[MG_MAX_ACTUATORS];
    bool driving[MG_MAX_ACTUATORS];   /* Driven during the previous tick */
    mg_fault_kind fault;
    int32_t fault_arg; /* Reason code, actuator index or move index, by kind */
} mg_state;

typedef struct {
    int32_t count[MG_MAX_ACTUATORS];
    bool present[MG_MAX_ACTUATORS];
    mg_event events[MG_MAX_EVENTS];
    int32_t event_count;
} mg_sample;

typedef struct {
    int32_t drive[MG_MAX_ACTUATORS];
    mg_stop stop;     /* How a zero drive stops */
    bool running;     /* setpoint and target are valid */
    int32_t setpoint[MG_MAX_ACTUATORS]; /* Counts expected at the next tick */
    int32_t target[MG_MAX_ACTUATORS];   /* Counts at the end of the current move */
    mg_note note;     /* Transition taken this tick */
    int32_t accepted; /* Index of the event the transition consumed, -1 for none */
    int32_t progress; /* 0 none, n > 0 when move n began, -1 when the program finished */
} mg_outputs;

/* Power-up: idle, every channel stopped, counts referenced to zero. */
void mg_initial(const mg_config *config, mg_state *state);

/* Advance one tick. Returns 0, or -1 for an invalid sample or configuration. `next` may be `state`. */
int mg_step(const mg_config *config, const mg_state *state, int32_t tick, const mg_sample *sample,
            mg_state *next, mg_outputs *out);

/* Travel after `elapsed` of `ticks` at constant speed, rounded half away from zero. */
int32_t mg_ramp(int32_t counts, int32_t elapsed, int32_t ticks);

/* Driver input high time in permille for one channel: high[0] input 1, high[1] input 2.
 * IN/IN uses slow decay: TI DRV8833 SLVSAR1E Table 2. PHASE/ENABLE: DRV8835 SLVSB18H Table 4.
 * Returns -1 when the scheme cannot produce the requested stop (PHASE/ENABLE cannot coast). */
int mg_levels(mg_control control, int32_t drive, mg_stop stop, int32_t high[2]);

#endif
