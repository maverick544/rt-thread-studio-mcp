/* SPDX-License-Identifier: Apache-2.0
 * STM32F407ZG and STM32F103C8/ZE, standalone flash boot at 0x08000000 (no loader offset).
 * Register layout and clock limits: ST RM0090, RM0008, DS8626, DS5319, DS5792.
 */
#include <rtthread.h>
#include "board.h"

extern uint32_t _sdata[], _edata[], _sidata[], _sbss[], _ebss[], _estack[];
extern void PendSV_Handler(void);
extern void HardFault_Handler(void);
void Reset_Handler(void);
void SysTick_Handler(void);

static void unexpected_irq(void)
{
    board_stop(1);
}

#ifdef UART1_TX_PIN
extern void USART1_IRQHandler(void);
#define IRQ37 USART1_IRQHandler
#else
#define IRQ37 unexpected_irq
#endif

/* Each supported density has a different number of external interrupts. */
__attribute__((used, section(".isr_vector"), aligned(512)))
const uintptr_t vectors[16 + BOARD_IRQ_COUNT] = {
    [0] = (uintptr_t)_estack,
    [1] = (uintptr_t)Reset_Handler,
    [2] = (uintptr_t)unexpected_irq,
    [3] = (uintptr_t)HardFault_Handler,
    [4 ... 6] = (uintptr_t)unexpected_irq,
    [11 ... 12] = (uintptr_t)unexpected_irq,
    [14] = (uintptr_t)PendSV_Handler,
    [15] = (uintptr_t)SysTick_Handler,
    [16 ... 16 + 36] = (uintptr_t)unexpected_irq,
    [16 + 37] = (uintptr_t)IRQ37,
    [16 + 38 ... 16 + BOARD_IRQ_COUNT - 1] = (uintptr_t)unexpected_irq
};

volatile uint32_t board_error;
uint32_t SystemCoreClock = BOARD_HSI_HZ;

void board_stop(uint32_t reason)
{
    __asm volatile("cpsid i" ::: "memory");
    board_error = reason;  /* Inspect with a debugger even if the clock failed. */
#ifdef TIM3_CH1_PIN
    if (RCC_APB1ENR & (1u << 1))
        REG32(0x40000420u) = 0; /* Disable TIM3 outputs if initialized. */
#endif
    for (;;) __asm volatile("wfi");
}

#ifdef BOARD_F1
#define RCC_CR      REG32(0x40021000u)
#define RCC_CFGR    REG32(0x40021004u)
#define FLASH_ACR   REG32(0x40022000u)
#else
#define RCC_CR      REG32(0x40023800u)
#define RCC_PLLCFGR REG32(0x40023804u)
#define RCC_CFGR    REG32(0x40023808u)
#define FLASH_ACR   REG32(0x40023c00u)
#endif

static void wait_clock(volatile uint32_t *reg, uint32_t mask, uint32_t value, uint32_t error)
{
    for (uint32_t n = 0; n < 2000000u; ++n)
        if ((*reg & mask) == value) return;
    board_stop(error);
}

static void clock_init(void)
{
    /* A reset starts on the internal oscillator. No bootloader is assumed. */
    RCC_CR |= 1u;
    wait_clock(&RCC_CR, 2u, 2u, 2);
    RCC_CFGR &= ~3u;
    wait_clock(&RCC_CFGR, 12u, 0, 3);
    RCC_CR &= ~(1u << 24);
    wait_clock(&RCC_CR, 1u << 25, 0, 4);
    RCC_CFGR = 0;
#ifdef BOARD_F1
# if BOARD_HZ == 72000000u || BOARD_HZ == 64000000u
    FLASH_ACR = (FLASH_ACR & ~15u) | (1u << 4) | 2u; /* prefetch, 2 WS */
    wait_clock(&FLASH_ACR, 7u, 2u, 5);
#  if BOARD_HZ == 72000000u && BOARD_HSE_HZ == 8000000u
    RCC_CR |= 1u << 16;
    wait_clock(&RCC_CR, 1u << 17, 1u << 17, 6);
    const uint32_t pll = (1u << 16) | (7u << 18); /* 8 MHz HSE x9 */
#  elif BOARD_HZ == 64000000u && !BOARD_HSE_HZ
    const uint32_t pll = 14u << 18; /* (8 MHz HSI / 2) x16 */
#  else
#   error "Unsupported STM32F1 PLL source"
#  endif
    RCC_CFGR = pll | (4u << 8) | (2u << 14); /* APB1 /2, ADC /6 */
    RCC_CR |= 1u << 24;
    wait_clock(&RCC_CR, 1u << 25, 1u << 25, 7);
    RCC_CFGR |= 2u;
    wait_clock(&RCC_CFGR, 12u, 8u, 8);
# elif BOARD_HZ != 8000000u || BOARD_HSE_HZ
#  error "Unsupported STM32F1 clock profile"
# endif
#elif BOARD_HZ == 84000000u
    /* Four wait states cover even 1.8 V at 84 MHz. Prefetch remains off. */
    FLASH_ACR = (FLASH_ACR & ~0x107u) | 4u;
    wait_clock(&FLASH_ACR, 7u, 4u, 5);
# if BOARD_HSE_HZ
    RCC_CR |= 1u << 16;
    wait_clock(&RCC_CR, 1u << 17, 1u << 17, 6);
    const uint32_t source = (1u << 22) | (BOARD_HSE_HZ / 1000000u);
# else
    const uint32_t source = 16u;
# endif
    /* Source/M = 1 MHz, VCO = 336 MHz, P = 4, Q = 7. Keep reserved bits. */
    RCC_PLLCFGR = (RCC_PLLCFGR & ~0x0f437fffu) | source |
                  (336u << 6) | (1u << 16) | (7u << 24);
    RCC_CR |= 1u << 24;
    wait_clock(&RCC_CR, 1u << 25, 1u << 25, 7);
    RCC_CFGR = 4u << 10;      /* APB1 /2, APB2 /1, AHB /1. */
    __asm volatile("dsb\nisb" ::: "memory");
    RCC_CFGR |= 2u;
    wait_clock(&RCC_CFGR, 12u, 8u, 8);
#elif BOARD_HZ != 16000000u || BOARD_HSE_HZ
# error "Unsupported clock profile"
#endif
    SystemCoreClock = BOARD_HZ;
}

void Reset_Handler(void)
{
    __asm volatile("cpsid i" ::: "memory");
#ifndef BOARD_F1
    REG32(0xe000ed88u) |= 0xfu << 20; /* FPU CP10 and CP11 */
#endif
    REG32(0xe000ed08u) = (uint32_t)vectors;
    __asm volatile("dsb\nisb" ::: "memory");
    const uint32_t *src = _sidata;
    for (uint32_t *dst = _sdata; dst < _edata; ++dst) *dst = *src++;
    for (uint32_t *dst = _sbss; dst < _ebss; ++dst) *dst = 0;
    clock_init();
    entry();
    board_stop(9);
}

void SysTick_Handler(void)
{
    rt_interrupt_enter();
    rt_tick_increase();
    rt_interrupt_leave();
}
