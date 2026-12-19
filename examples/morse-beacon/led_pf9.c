/* STM32F407 Explorer | PF9 active-low LED | RT-Thread 5.2.1
 * Standalone teaching driver for the Studio QEMU board.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <rtthread.h>
#include <rthw.h>
#include <stdint.h>

/* STM32F407, RM0090: RCC AHB1ENR, GPIOF mode, type, output data. */
#define MMIO32(addr)       (*(volatile uint32_t *)(addr))
#define RCC_AHB1ENR        MMIO32(0x40023830u)
#define GPIOF_MODER        MMIO32(0x40021400u)
#define GPIOF_OTYPER       MMIO32(0x40021404u)
#define GPIOF_PUPDR        MMIO32(0x4002140cu)
#define GPIOF_ODR          MMIO32(0x40021414u)
#define GPIOF_CLOCK        (1u << 5)
#define PF9                (1u << 9)
#define MODE_SHIFT         (9u * 2u)
/* One Morse time unit per timer interrupt. */
#define LED_HALF_MS        200

/* K (-.-), followed by a seven-unit word gap. Even phases drive PF9 low.
 * Every mark/space gets its full duration starting on a timer boundary.
 */
static const uint8_t k_units[] = {3u, 1u, 1u, 1u, 3u, 7u};
static volatile uint8_t next_phase;
static volatile uint8_t units_left;

static struct rt_timer blink_timer;
static volatile rt_bool_t automatic;
static volatile rt_uint32_t transitions;

static rt_bool_t led_is_on(void)
{
    return (GPIOF_ODR & PF9) == 0u;
}

static void led_write(rt_bool_t on)
{
    /* The bundled QEMU 4.2 model does not mirror BSRR into ODR.
     * Update just PF9 under a short interrupt lock. Low means LED on.
     */
    rt_base_t level = rt_hw_interrupt_disable();
    const uint32_t pins = GPIOF_ODR;
    GPIOF_ODR = on ? (pins & ~PF9) : (pins | PF9);
    rt_hw_interrupt_enable(level);
}

static void blink_tick(void *argument)
{
    RT_UNUSED(argument);
    if (!automatic)
        return;

    if (units_left == 0u)
    {
        const uint8_t phase = next_phase;
        const rt_bool_t was_on = led_is_on();
        const rt_bool_t mark = (phase & 1u) == 0u;

        led_write(mark);
        if (led_is_on() != was_on)
            ++transitions;

        units_left = k_units[phase];
        next_phase = (phase + 1u < sizeof(k_units) / sizeof(k_units[0]))
                   ? (uint8_t)(phase + 1u) : 0u;
    }
    --units_left;
}

static int pf9_setup(void)
{
    RCC_AHB1ENR |= GPIOF_CLOCK;
    (void)RCC_AHB1ENR;
    led_write(RT_FALSE);
    GPIOF_OTYPER &= ~PF9;
    GPIOF_PUPDR &= ~(3u << MODE_SHIFT);
    GPIOF_MODER = (GPIOF_MODER & ~(3u << MODE_SHIFT)) | (1u << MODE_SHIFT);
    automatic = RT_TRUE;
    rt_timer_init(&blink_timer, "blink9", blink_tick, RT_NULL,
                  rt_tick_from_millisecond(LED_HALF_MS),
                  RT_TIMER_FLAG_PERIODIC | RT_TIMER_FLAG_HARD_TIMER);
    return rt_timer_start(&blink_timer);
}
INIT_APP_EXPORT(pf9_setup);

static int led(int argc, char **argv)
{
    const char *action = argc == 2 ? argv[1] : "status";
    const rt_bool_t on = rt_strcmp(action, "on") == 0;
    const rt_bool_t off = rt_strcmp(action, "off") == 0;
    const rt_bool_t blink = rt_strcmp(action, "auto") == 0;
    if (argc > 2 || (!on && !off && !blink && rt_strcmp(action, "status")))
    {
        rt_kprintf("usage: led on|off|auto|status\n");
        return -RT_EINVAL;
    }

    /* Serialize a shell command and the timer ISR, then print with IRQs enabled. */
    rt_base_t level = rt_hw_interrupt_disable();
    if (on || off)
    {
        automatic = RT_FALSE;
        led_write(on);
    }
    else if (blink)
    {
        /* A manual override may have interrupted a mark. Start a fresh K
         * on the next timer boundary, regardless of the previous phase. */
        led_write(RT_FALSE);
        next_phase = 0u;
        units_left = 0u;
        automatic = RT_TRUE;
    }

    const rt_bool_t active = automatic;
    const uint32_t count = transitions;
    const uint32_t pin = (GPIOF_ODR >> 9) & 1u;
    const uint32_t mode = (GPIOF_MODER >> MODE_SHIFT) & 3u;
    rt_hw_interrupt_enable(level);
    rt_kprintf("PF9 cmd=%s mode=%lu odr=%lu led=%s auto=%lu flips=%lu\n",
               action, (unsigned long)mode, (unsigned long)pin, pin ? "OFF" : "ON",
               (unsigned long)active, (unsigned long)count);
    return RT_EOK;
}
MSH_CMD_EXPORT(led, control PF9 on off auto status);

