/* SPDX-License-Identifier: Apache-2.0
 * STM32F407ZG / STM32F103C8 / STM32F103ZE board support. No vendor HAL or external RAM.
 * Only pins explicitly selected in board.h are configured.
 */
#include <rtthread.h>
#include <rthw.h>
#include "board.h"

extern uint32_t _ebss[], __heap_limit[];
#ifdef BOARD_F1
#define RCC_APB2ENR REG32(0x40021018u)
#define GPIO_BASE(pin) (0x40010800u + ((pin) >> 4) * 0x400u)
#define GPIO_BSRR(pin) REG32(GPIO_BASE(pin) + 0x10u)
#define USART1_BASE 0x40013800u
#define USART1_CLK (1u << 14)
#define ADC_BASE 0x40012400u
#define ADC_CLK (1u << 9)
#else
#define RCC_AHB1ENR REG32(0x40023830u)
#define RCC_APB2ENR REG32(0x40023844u)
#define GPIO_BASE(pin) (0x40020000u + ((pin) >> 4) * 0x400u)
#define GPIO_BSRR(pin) REG32(GPIO_BASE(pin) + 0x18u)
#define USART1_BASE 0x40011000u
#define USART1_CLK (1u << 4)
#define ADC_BASE 0x40012000u
#define ADC_CLK (1u << 8)
#endif
#define GPIO_BIT(pin)  ((pin) & 15u)

#if defined(LED_PIN) || defined(UART1_TX_PIN) || defined(ADC1_IN_PIN) || defined(TIM3_CH1_PIN)
static void gpio_clock(unsigned pin)
{
#ifdef BOARD_F1
    RCC_APB2ENR |= 1u << (2u + (pin >> 4));
    (void)RCC_APB2ENR;
#else
    RCC_AHB1ENR |= 1u << (pin >> 4);
    (void)RCC_AHB1ENR; /* Peripheral clock enable propagation delay */
#endif
}

static void gpio_mode(unsigned pin, unsigned mode, unsigned af, unsigned pull)
{
    const unsigned addr = GPIO_BASE(pin), bit = GPIO_BIT(pin);
#ifdef BOARD_F1
    /* F1 uses one four-bit mode per GPIO in CRL/CRH. Remap is in AFIO. */
    RT_UNUSED(af);
    const unsigned cr = addr + (bit / 8u) * 4u, shift = (bit % 8u) * 4u;
    unsigned field = 0; /* analog input */
    if (mode == 1u) field = (pin == PORT_C * 16u + 13u) ? 6u : 2u; /* PC13 open drain */
    if (mode == 2u && !pull) field = 10u; /* 2 MHz alternate push-pull */
    if (mode == 2u && pull)
    {
        GPIO_BSRR(pin) = 1u << bit;
        field = 8u; /* input with pull-up */
    }
    REG32(cr) = (REG32(cr) & ~(15u << shift)) | (field << shift);
#else
    const unsigned shift = 2u * bit, mask = 3u << shift;
    const unsigned afr = addr + 0x20u + (bit / 8u) * 4u, idx = 4u * (bit % 8u);
    REG32(addr + 4u) &= ~(1u << bit); /* push-pull */
    REG32(addr + 8u) &= ~mask;        /* low speed */
    REG32(addr + 12u) = (REG32(addr + 12u) & ~mask) | (pull << shift);
    REG32(afr) = (REG32(afr) & ~(15u << idx)) | (af << idx);
    REG32(addr) = (REG32(addr) & ~mask) | (mode << shift);
#endif
}
#endif

#ifdef LED_PIN
void board_led(int on)
{
    const unsigned high = (!!on) ^ LED_ACTIVE_LOW;
    GPIO_BSRR(LED_PIN) = 1u << (GPIO_BIT(LED_PIN) + (high ? 0u : 16u));
}
#endif

#ifdef ADC1_IN_PIN
#ifdef BOARD_F1
static void adc_calibrate(uint32_t bit)
{
    REG32(ADC_BASE + 8u) |= bit;
    for (unsigned i = 0; i < 100000u; ++i)
        if (!(REG32(ADC_BASE + 8u) & bit)) return;
    board_stop(16);
}
#endif

static void adc_init(void)
{
    gpio_clock(ADC1_IN_PIN);
    gpio_mode(ADC1_IN_PIN, 3u, 0u, 0u);
    RCC_APB2ENR |= ADC_CLK;
    (void)RCC_APB2ENR;
    REG32(ADC_BASE + 4u) = 0;        /* 12-bit, no scan */
    REG32(ADC_BASE + 0x2cu) = 0;     /* one conversion */
    REG32(ADC_BASE + 0x34u) = ADC_CHANNEL;
    REG32(ADC_BASE + 0x10u) = 0x3fffffffu;
#ifdef BOARD_F1
    REG32(ADC_BASE + 0x0cu) = 0xffffffu;    /* 239.5 cycles */
    REG32(ADC_BASE + 8u) = (1u << 20) | (7u << 17) | 1u;
#else
    REG32(0x40012304u) = 1u << 16;   /* ADCPRE /4 */
    REG32(ADC_BASE + 0x0cu) = 0x07ffffffu;  /* 480 cycles */
    REG32(ADC_BASE + 8u) = 1u;
#endif
    for (unsigned i = 0; i < 1024u; ++i) __asm volatile("nop");
#ifdef BOARD_F1
    adc_calibrate(1u << 3); /* RSTCAL */
    adc_calibrate(1u << 2); /* CAL */
    (void)REG32(ADC_BASE + 0x4cu);
#endif
}
#endif

int board_adc_read(void)
{
#ifdef ADC1_IN_PIN
#ifdef BOARD_F1
    REG32(ADC_BASE + 8u) |= 1u << 22;
#else
    REG32(ADC_BASE + 8u) |= 1u << 30;
#endif
    for (unsigned i = 0; i < 100000u; ++i)
        if (REG32(ADC_BASE) & 2u) return (int)(REG32(ADC_BASE + 0x4cu) & 0xfffu);
    return -2;
#else
    return -1;
#endif
}

#ifdef TIM3_CH1_PIN
static void pwm_init(void)
{
    gpio_clock(TIM3_CH1_PIN);
    RCC_APB1ENR |= 1u << 1;
    (void)RCC_APB1ENR;
    REG32(0x40000400u) = 1u << 7; /* ARPE, stopped */
    REG32(0x40000420u) = 0;
    REG32(0x40000428u) = PWM_PSC;
    REG32(0x4000042cu) = PWM_ARR;
    REG32(0x40000434u) = PWM_CCR;
    REG32(0x40000418u) = (6u << 4) | (1u << 3); /* PWM1, preload */
    REG32(0x40000414u) = 1u; /* UG transfers prescaler and period */
    REG32(0x40000410u) = 0;
    REG32(0x40000420u) = 1u;
    gpio_mode(TIM3_CH1_PIN, 2u, 2u, 0u);
    REG32(0x40000400u) |= 1u;
}
#endif

/* Both profiles retain the standard device framework and FinSH. Without an
 * explicitly selected UART the shell sleeps, and output goes to a RAM ring. */
static struct rt_device console;
volatile uint32_t board_uart_drops;

#ifdef UART1_TX_PIN
#define UART_SR  REG32(USART1_BASE + 0x00u)
#define UART_DR  REG32(USART1_BASE + 0x04u)
#define UART_BRR REG32(USART1_BASE + 0x08u)
#define UART_CR1 REG32(USART1_BASE + 0x0cu)
static volatile uint8_t rx_fifo[256], rx_head, rx_tail;

void USART1_IRQHandler(void)
{
    rt_interrupt_enter();
    const uint32_t sr = UART_SR;
    if (sr & 0x2fu)
    {
        /* Reading status then data clears RXNE and any receive errors. */
        const uint8_t data = (uint8_t)UART_DR;
        const uint8_t next = (uint8_t)(rx_head + 1u);
        if ((sr & 0x0fu) || !(sr & 0x20u) || next == rx_tail)
            ++board_uart_drops;
        else
        {
            rx_fifo[rx_head] = data;
            rx_head = next;
            if (console.rx_indicate)
                console.rx_indicate(&console, (uint8_t)(next - rx_tail));
        }
    }
    rt_interrupt_leave();
}

static int put_byte(uint8_t data)
{
    for (unsigned i = 0; i < 100000u; ++i)
    {
        if (UART_SR & 0x80u)
        {
            UART_DR = data;
            return 1;
        }
    }
    ++board_uart_drops;
    return 0;
}

static void uart_init(void)
{
    gpio_clock(UART1_TX_PIN);
    gpio_clock(UART1_RX_PIN);
    RCC_APB2ENR |= USART1_CLK;
    (void)RCC_APB2ENR;
    UART_CR1 = 0;
    UART_BRR = UART_DIV;
    REG32(USART1_BASE + 0x10u) = 0; /* 8N1, no flow control */
    REG32(USART1_BASE + 0x14u) = 0;
    UART_CR1 = (1u << 13) | (1u << 3) | (1u << 2);
    gpio_mode(UART1_RX_PIN, 2u, 7u, 1u);
    gpio_mode(UART1_TX_PIN, 2u, 7u, 0u);
    (void)UART_SR;
    (void)UART_DR;
    *(volatile uint8_t *)(0xe000e400u + 37u) = 0xd0u;
    REG32(0xe000e104u) = 1u << (37u - 32u); /* NVIC_ISER1 */
    UART_CR1 |= 1u << 5;
}
#else
volatile uint8_t board_log[1024];
volatile unsigned board_log_head;
static int put_byte(uint8_t data)
{
    board_log[board_log_head++ & 1023u] = data;
    return 1;
}
#endif

static rt_ssize_t console_write(rt_device_t dev, rt_off_t pos, const void *buf, rt_size_t len)
{
    RT_UNUSED(dev);
    RT_UNUSED(pos);
    const uint8_t *src = buf;
    rt_size_t n = 0;
    while (n < len)
    {
        if (src[n] == '\n' && !put_byte('\r')) break;
        if (!put_byte(src[n])) break;
        ++n;
    }
    return (rt_ssize_t)n;
}

static rt_ssize_t console_read(rt_device_t dev, rt_off_t pos, void *buf, rt_size_t len)
{
    RT_UNUSED(dev);
    RT_UNUSED(pos);
#ifdef UART1_TX_PIN
    uint8_t *dst = buf;
    rt_size_t n = 0;
    while (n < len && rx_tail != rx_head)
    {
        dst[n++] = rx_fifo[rx_tail];
        ++rx_tail;
    }
    return (rt_ssize_t)n;
#else
    RT_UNUSED(buf);
    RT_UNUSED(len);
    return 0;
#endif
}

static void idle_wait(void)
{
    __asm volatile("dsb\nwfi\nisb" ::: "memory");
}

static int board_idle_init(void)
{
    return rt_thread_idle_sethook(idle_wait);
}
INIT_APP_EXPORT(board_idle_init);

void rt_hw_board_init(void)
{
    rt_system_heap_init(_ebss, __heap_limit);
#if defined(BOARD_F1) && (defined(UART1_TX_PIN) || defined(TIM3_CH1_PIN))
    RCC_APB2ENR |= 1u;
    (void)RCC_APB2ENR;
    /* Full known reset configuration, preserving JTAG/SWD. SWJ_CFG reads are undefined. */
    REG32(0x40010004u) = BOARD_F1_REMAP;
#endif
#ifdef UART1_TX_PIN
    uart_init();
#endif
    console.type = RT_Device_Class_Char;
    console.write = console_write;
    console.read = console_read;
    if (rt_device_register(&console, RT_CONSOLE_DEVICE_NAME,
          RT_DEVICE_FLAG_RDWR | RT_DEVICE_FLAG_INT_RX | RT_DEVICE_FLAG_STREAM) != RT_EOK)
        board_stop(10);
    rt_console_set_device(RT_CONSOLE_DEVICE_NAME);
    if (rt_console_get_device() != &console) board_stop(11);
#ifdef LED_PIN
    gpio_clock(LED_PIN);
    board_led(0);   /* pre-load the inactive level before changing MODER */
    gpio_mode(LED_PIN, 1u, 0u, 0u);
#endif
#ifdef ADC1_IN_PIN
    adc_init();
#endif
    rt_components_board_init();
#ifdef TIM3_CH1_PIN
    pwm_init();
#endif
    REG32(0xe000ed20u) |= 0xff000000u;
    REG32(0xe000e014u) = BOARD_HZ / RT_TICK_PER_SECOND - 1u;
    REG32(0xe000e018u) = 0u;
    REG32(0xe000e010u) = 7u; /* Processor clock, tick interrupt, counter */
}
