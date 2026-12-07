/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Main program body
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "adc.h"
#include "dma.h"
#include "tim.h"
#include "usb_device.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include <stdlib.h>
#include <string.h>
#include "usbd_cdc_if.h"
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define NUM_CHANNELS      2U
#define SAMPLES_PER_HALF  256U
#define ADC_HALF_LEN      (SAMPLES_PER_HALF * NUM_CHANNELS)
#define ADC_BUF_LEN       (ADC_HALF_LEN * 2U)
#define PKT_HDR_LEN       10U
#define PKT_PAYLOAD_LEN   (ADC_HALF_LEN * 2U)
#define PKT_TOTAL_LEN     (PKT_HDR_LEN + PKT_PAYLOAD_LEN + 1U)
#define DEFAULT_SRATE_HZ  10000UL
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/

/* USER CODE BEGIN PV */
static uint16_t adc_buf[ADC_BUF_LEN];
static uint8_t tx_pkt[PKT_TOTAL_LEN];
static volatile uint8_t dma_half_ready = 0U;
static volatile uint8_t dma_full_ready = 0U;
static uint32_t sample_rate_hz = DEFAULT_SRATE_HZ;
/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */
static void send_adc_packet(const uint16_t *samples);
static void set_sample_rate(uint32_t hz);
static void process_usb_commands(void);
/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */

/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{

  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  /* Reset of all peripherals, Initializes the Flash interface and the Systick. */
  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  /* Configure the system clock */
  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  /* Initialize all configured peripherals */
  MX_GPIO_Init();
  MX_DMA_Init();
  MX_USB_DEVICE_Init();
  MX_ADC1_Init();
  MX_TIM2_Init();
  /* USER CODE BEGIN 2 */
  uint32_t last_led = 0U;

  if (HAL_ADC_Start_DMA(&hadc1, (uint32_t *)adc_buf, ADC_BUF_LEN) != HAL_OK)
  {
    Error_Handler();
  }
  if (HAL_TIM_Base_Start(&htim2) != HAL_OK)
  {
    Error_Handler();
  }
  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
    process_usb_commands();

    if (dma_half_ready)
    {
      dma_half_ready = 0U;
      send_adc_packet(&adc_buf[0]);
    }
    if (dma_full_ready)
    {
      dma_full_ready = 0U;
      send_adc_packet(&adc_buf[ADC_HALF_LEN]);
    }

    uint32_t now = HAL_GetTick();
    if ((now - last_led) >= 500U)
    {
      last_led = now;
      HAL_GPIO_TogglePin(GPIOC, GPIO_PIN_13);
    }
  }
  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  /** Configure the main internal regulator output voltage
  */
  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  /** Initializes the RCC Oscillators according to the specified parameters
  * in the RCC_OscInitTypeDef structure.
  */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLM = 25;
  RCC_OscInitStruct.PLL.PLLN = 192;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV2;
  RCC_OscInitStruct.PLL.PLLQ = 4;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  /** Initializes the CPU, AHB and APB buses clocks
  */
  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_3) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */
static void send_adc_packet(const uint16_t *samples)
{
  if (!CDC_IsTxReady())
  {
    return;
  }

  tx_pkt[0] = 0xAAU;
  tx_pkt[1] = 0x55U;
  tx_pkt[2] = 0x02U;
  tx_pkt[3] = (uint8_t)NUM_CHANNELS;

  uint32_t srate = sample_rate_hz;
  tx_pkt[4] = (uint8_t)(srate & 0xFFU);
  tx_pkt[5] = (uint8_t)((srate >> 8) & 0xFFU);
  tx_pkt[6] = (uint8_t)((srate >> 16) & 0xFFU);
  tx_pkt[7] = (uint8_t)((srate >> 24) & 0xFFU);

  uint16_t n_samples = SAMPLES_PER_HALF;
  tx_pkt[8] = (uint8_t)(n_samples & 0xFFU);
  tx_pkt[9] = (uint8_t)((n_samples >> 8) & 0xFFU);

  memcpy(&tx_pkt[PKT_HDR_LEN], samples, PKT_PAYLOAD_LEN);

  uint8_t xsum = 0U;
  for (uint16_t i = 2U; i < (PKT_HDR_LEN + PKT_PAYLOAD_LEN); i++)
  {
    xsum ^= tx_pkt[i];
  }
  tx_pkt[PKT_HDR_LEN + PKT_PAYLOAD_LEN] = xsum;

  CDC_Transmit_FS(tx_pkt, PKT_TOTAL_LEN);
}

static void set_sample_rate(uint32_t hz)
{
  if (hz < 500UL)
  {
    hz = 500UL;
  }
  if (hz > 100000UL)
  {
    hz = 100000UL;
  }

  uint32_t ticks = 96000000UL / hz;
  if (ticks < 2UL)
  {
    ticks = 2UL;
  }

  __HAL_TIM_DISABLE(&htim2);
  __HAL_TIM_SET_PRESCALER(&htim2, 0U);
  __HAL_TIM_SET_AUTORELOAD(&htim2, ticks - 1UL);
  __HAL_TIM_SET_COUNTER(&htim2, 0U);
  TIM2->EGR = TIM_EGR_UG;
  sample_rate_hz = 96000000UL / ticks;
  __HAL_TIM_ENABLE(&htim2);
}

static void process_usb_commands(void)
{
  char cmd[32];
  if (!CDC_PopCommand(cmd, sizeof(cmd)))
  {
    return;
  }
  if (strncmp(cmd, "SR ", 3) == 0)
  {
    uint32_t hz = (uint32_t)strtoul(&cmd[3], NULL, 10);
    if (hz > 0UL)
    {
      set_sample_rate(hz);
    }
  }
}

void HAL_ADC_ConvHalfCpltCallback(ADC_HandleTypeDef *hadc)
{
  if (hadc->Instance == ADC1)
  {
    dma_half_ready = 1U;
  }
}

void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc)
{
  if (hadc->Instance == ADC1)
  {
    dma_full_ready = 1U;
  }
}
/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  /* User can add his own implementation to report the HAL error return state */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}
#ifdef USE_FULL_ASSERT
/**
  * @brief  Reports the name of the source file and the source line number
  *         where the assert_param error has occurred.
  * @param  file: pointer to the source file name
  * @param  line: assert_param error line source number
  * @retval None
  */
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* User can add his own implementation to report the file name and line number,
     ex: printf("Wrong parameters value: file %s on line %d\r\n", file, line) */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */
